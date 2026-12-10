"""Регистр накопления «Остатки товаров» (вид регистра — остатки).

Измерения: организация, склад, товар. Ресурсы: количество и стоимость (в основной валюте).
Движение «приход» увеличивает остаток, «расход» уменьшает. Остатки разных организаций
ведутся раздельно, даже на общем складе.

Себестоимость считается отдельно по организации, складу и товару, методом организации:
- средневзвешенная (average): расход списывает количество × (стоимость остатка / количество остатка)
  на момент документа;
- ФИФО (fifo): расход списывает стоимость самых ранних по времени поступления партий;
- по цене продажи (retail): ресурс «стоимость» ведётся в ценах продажи (с НДС), расход списывает
  продажную стоимость по средней; наценка и НДС в продажной стоимости — в регистре
  «Торговая наценка» (reg_retail_movement), на расход они распределяются по среднему проценту
  наценки склада за месяц (recalc_retail).
Если списывается весь остаток (вся партия) — списывается вся его стоимость (без копеек «в хвосте»).
При изменении задним числом стоимость всех более поздних расходов пересчитывается.

Порядок событий: день документа, затем порядковый номер документа в этом дне
(day_order в таблице document; меняется пользователем вручную).

Хранение:
- reg_stock_movement — движения, по строке на строку документа;
- reg_stock_totals   — итоги по месяцам (приход и расход), ведутся вместе с движениями.
Остаток на дату = итоги полных месяцев до этой даты + движения внутри месяца.

Ключ измерений в этом модуле — кортеж (organization_id, warehouse_id, product_id).
"""
import hashlib
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

import psycopg

from .errors import NegativeBalanceError
from .pricing import distribute

RECEIPT = "receipt"
EXPENSE = "expense"

END_OF_DAY = "end"      # остаток на конец дня: с движениями этого дня
START_OF_DAY = "start"  # остаток на начало дня: без движений этого дня

# Пространство advisory-блокировок дней (первое число пары ключей).
_LOCK_DAY = 1

Key = tuple[int, int, int]  # (organization_id, warehouse_id, product_id)


@dataclass(frozen=True)
class Movement:
    movement: str  # RECEIPT или EXPENSE
    period: date
    organization_id: int
    warehouse_id: int
    product_id: int
    quantity: Decimal  # 0 — только изменение стоимости (переоценка в рознице)
    amount: Decimal | None = None  # стоимость прихода; у расхода считает регистр
    # Только для организаций «по цене продажи»: НДС и наценка в продажной стоимости строки
    # (у прихода и переоценки — из документа; у расхода считает регистр).
    retail_vat: Decimal | None = None
    retail_margin: Decimal | None = None
    retail_loss: Decimal = Decimal(0)  # переоценка: потеря от обесценения (уценка ниже себестоимости)

    @property
    def key(self) -> Key:
        return (self.organization_id, self.warehouse_id, self.product_id)


def _arrays(keys) -> tuple[list, list, list]:
    keys = list(keys)
    return [k[0] for k in keys], [k[1] for k in keys], [k[2] for k in keys]


# --- Блокировки -----------------------------------------------------------------

def lock_days(conn, days, shared: bool = False) -> None:
    """Блокирует дни (порядок документов внутри дня). Всегда раньше блокировок измерений."""
    fn = "pg_advisory_xact_lock_shared" if shared else "pg_advisory_xact_lock"
    for day in sorted(set(days)):
        conn.execute(f"SELECT {fn}(%s, %s)", (_LOCK_DAY, day.toordinal()))


def lock_dims(conn, keys) -> None:
    """Блокирует сочетания (организация, склад, товар) в фиксированном порядке.

    Проведения по одному сочетанию идут строго по очереди, поэтому два пользователя
    не спишут один и тот же остаток. Ключ — одно 64-битное число (хеш); он не пересекается
    с ключами дней и нумерации, у которых два числа. Совпадение хешей лишь заставит подождать.
    """
    keys = list(keys)
    hashes = {_dim_hash(k) for k in keys}
    # Наценка в рознице считается по складу целиком: склад организации-розницы блокируется весь.
    orgs = list({k[0] for k in keys})
    if orgs:
        retail = {r["id"] for r in conn.execute(
            "SELECT id FROM catalog_organization WHERE id = ANY(%s) AND cost_method = 'retail'", (orgs,))}
        hashes |= {_dim_hash(("retail", k[0], k[1])) for k in keys if k[0] in retail}
    for h in sorted(hashes):
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (h,))


def _dim_hash(key: tuple) -> int:
    digest = hashlib.blake2b(f"stock:{key[0]}:{key[1]}:{key[2]}".encode(), digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=True)


# --- Запись движений ----------------------------------------------------------------

def write_movements(conn: psycopg.Connection, recorder_id: int, movements: list[Movement]) -> None:
    """Заменяет набор движений регистратора новым и проверяет остатки.

    Вызывается внутри транзакции документа. Пустой список = отмена проведения.
    При уходе остатка в минус бросает NegativeBalanceError; вызывающий код откатывает транзакцию.
    """
    old = conn.execute(
        "SELECT organization_id, warehouse_id, product_id, min(period) AS period "
        "FROM reg_stock_movement WHERE recorder_id = %s GROUP BY 1, 2, 3",
        (recorder_id,),
    ).fetchall()

    affected: dict[Key, date] = {}
    for r in old:
        affected[(r["organization_id"], r["warehouse_id"], r["product_id"])] = r["period"]
    for m in movements:
        affected[m.key] = min(affected.get(m.key, m.period), m.period)

    lock_dims(conn, affected)

    # Старые движения: вычитаем из итогов и удаляем.
    conn.execute(
        """
        UPDATE reg_stock_totals t
        SET receipt = t.receipt - o.receipt, expense = t.expense - o.expense,
            receipt_amount = t.receipt_amount - o.receipt_amount, expense_amount = t.expense_amount - o.expense_amount
        FROM (SELECT date_trunc('month', period)::date AS month, organization_id, warehouse_id, product_id,
                     coalesce(sum(quantity) FILTER (WHERE movement = 'receipt'), 0) AS receipt,
                     coalesce(sum(quantity) FILTER (WHERE movement = 'expense'), 0) AS expense,
                     coalesce(sum(amount) FILTER (WHERE movement = 'receipt'), 0) AS receipt_amount,
                     coalesce(sum(amount) FILTER (WHERE movement = 'expense'), 0) AS expense_amount
              FROM reg_stock_movement WHERE recorder_id = %s GROUP BY 1, 2, 3, 4) o
        WHERE t.month = o.month AND t.organization_id = o.organization_id
          AND t.warehouse_id = o.warehouse_id AND t.product_id = o.product_id
        """,
        (recorder_id,),
    )
    conn.execute("DELETE FROM reg_stock_movement WHERE recorder_id = %s", (recorder_id,))
    conn.execute("DELETE FROM reg_retail_movement WHERE recorder_id = %s", (recorder_id,))

    # Новые движения: записываем и прибавляем к итогам.
    if movements:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO reg_stock_movement (recorder_id, line_no, period, movement, "
                "organization_id, warehouse_id, product_id, quantity, amount) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    (recorder_id, i, m.period, m.movement, m.organization_id, m.warehouse_id,
                     m.product_id, m.quantity, m.amount if m.movement == RECEIPT and m.amount is not None else 0)
                    for i, m in enumerate(movements, start=1)
                ],
            )
            cur.executemany(
                "INSERT INTO reg_retail_movement (recorder_id, line_no, period, kind, organization_id, "
                "warehouse_id, product_id, vat, margin, loss) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    (recorder_id, i, m.period,
                     EXPENSE if m.movement == EXPENSE else ("revaluation" if m.quantity == 0 else RECEIPT),
                     m.organization_id, m.warehouse_id, m.product_id,
                     m.retail_vat, m.retail_margin or 0, m.retail_loss)
                    for i, m in enumerate(movements, start=1) if m.retail_vat is not None
                ],
            )
        conn.execute(
            """
            INSERT INTO reg_stock_totals (month, organization_id, warehouse_id, product_id, receipt, expense,
                                          receipt_amount, expense_amount)
            SELECT date_trunc('month', period)::date, organization_id, warehouse_id, product_id,
                   coalesce(sum(quantity) FILTER (WHERE movement = 'receipt'), 0),
                   coalesce(sum(quantity) FILTER (WHERE movement = 'expense'), 0),
                   coalesce(sum(amount) FILTER (WHERE movement = 'receipt'), 0),
                   coalesce(sum(amount) FILTER (WHERE movement = 'expense'), 0)
            FROM reg_stock_movement WHERE recorder_id = %s GROUP BY 1, 2, 3, 4
            ON CONFLICT (organization_id, warehouse_id, product_id, month) DO UPDATE
            SET receipt = reg_stock_totals.receipt + excluded.receipt,
                expense = reg_stock_totals.expense + excluded.expense,
                receipt_amount = reg_stock_totals.receipt_amount + excluded.receipt_amount,
                expense_amount = reg_stock_totals.expense_amount + excluded.expense_amount
            """,
            (recorder_id,),
        )
    conn.execute(
        "DELETE FROM reg_stock_totals WHERE receipt = 0 AND expense = 0 "
        "AND receipt_amount = 0 AND expense_amount = 0 "
        "AND (organization_id, warehouse_id, product_id) IN "
        "(SELECT * FROM unnest(%s::bigint[], %s::bigint[], %s::bigint[]))",
        _arrays(affected),
    )

    check_no_negative(conn, affected)
    recalc_costs(conn, affected)


def recalc_costs(conn, affected: dict[Key, date]) -> None:
    """Пересчитывает стоимость расходов по средней, начиная с дня `since` для каждого сочетания.

    Идёт по движениям в порядке «день, номер в дне, строка», ведя остаток (количество и стоимость),
    и исправляет стоимость расходов, которая изменилась; итоги по месяцам правятся на разницу.
    Вызывающий код должен заранее заблокировать сочетания через lock_dims.
    """
    if not affected:
        return
    unit = Decimal(1).scaleb(-_money_decimals(conn))
    methods = {r["id"]: r["cost_method"] for r in conn.execute(
        "SELECT id, cost_method FROM catalog_organization WHERE id = ANY(%s)",
        (list({k[0] for k in affected}),)).fetchall()}
    changes = []  # (recorder_id, line_no, новая стоимость, разница, месяц, ключ)
    retail: dict = {}  # (организация, склад) -> с какого дня пересчитать наценку
    for key, since in affected.items():
        if methods[key[0]] == "retail":
            wh = (key[0], key[1])
            retail[wh] = min(retail.get(wh, since), since)
        qty, amt = _opening(conn, key, since)
        fifo = methods[key[0]] == "fifo"
        layers = _fifo_opening(conn, key, since, qty, amt) if fifo else None
        rows = conn.execute(
            "SELECT m.recorder_id, m.line_no, m.period, m.movement, m.quantity, m.amount "
            "FROM reg_stock_movement m JOIN document d ON d.id = m.recorder_id "
            "WHERE m.organization_id = %s AND m.warehouse_id = %s AND m.product_id = %s AND m.period >= %s "
            "ORDER BY m.period, d.day_order, m.line_no", (*key, since)).fetchall()
        for r in rows:
            if r["movement"] == RECEIPT:
                qty += r["quantity"]
                amt += r["amount"]
                if fifo:
                    layers.append([r["quantity"], r["amount"]])
                continue
            if qty <= 0:  # остаток в минусе: проверка остатков уже отклонила бы такую операцию
                cost = Decimal(0).quantize(unit)
            elif fifo:
                cost = _fifo_take(layers, r["quantity"], unit)
            elif r["quantity"] >= qty:
                cost = amt  # списывается весь остаток — вся его стоимость
            else:
                cost = (amt * r["quantity"] / qty).quantize(unit, rounding=ROUND_HALF_UP)
            qty -= r["quantity"]
            amt -= cost
            if cost != r["amount"]:
                changes.append((r["recorder_id"], r["line_no"], cost, cost - r["amount"],
                                _first_of_month(r["period"]), key))
    if changes:
        _apply_cost_changes(conn, changes)
    for (org, wh), since in sorted(retail.items()):
        recalc_retail(conn, org, wh, since)


def _apply_cost_changes(conn, changes: list) -> None:
    with conn.cursor() as cur:
        cur.executemany("UPDATE reg_stock_movement SET amount = %s WHERE recorder_id = %s AND line_no = %s",
                        [(c[2], c[0], c[1]) for c in changes])
        deltas: dict = {}
        for c in changes:
            deltas[(c[5], c[4])] = deltas.get((c[5], c[4]), 0) + c[3]
        cur.executemany(
            "UPDATE reg_stock_totals SET expense_amount = expense_amount + %s "
            "WHERE organization_id = %s AND warehouse_id = %s AND product_id = %s AND month = %s",
            [(delta, *key, month) for (key, month), delta in deltas.items() if delta])


def recalc_retail(conn, organization_id: int, warehouse_id: int, since: date) -> None:
    """Распределяет НДС и наценку на расход склада организации-розницы, с месяца дня since.

    Средний процент наценки — за месяц по складу и группе наценки товара (П(С)БО 9, п. 21;
    товары без группы — своя общая группа):
      (наценка на начало месяца + наценка поступивших) / (продажная стоимость на начало + поступивших).
    Настройка организации margin_includes_vat:
    - да: процент считается от продажной стоимости с НДС, НДС входит в наценку;
      НДС из списанной наценки выделяется пропорционально;
    - нет: НДС в продажной стоимости расхода считается по ставке строки, а процент наценки —
      от продажной стоимости без НДС.
    Если за месяц группа продана целиком — списываются вся её наценка и весь НДС (без копеек в хвосте).
    Вызывающий код должен заранее заблокировать склад (lock_dims).
    """
    decimals = _money_decimals(conn)
    month = _first_of_month(since)
    org = conn.execute("SELECT margin_includes_vat, vat_payer FROM catalog_organization WHERE id = %s",
                       (organization_id,)).fetchone()
    params = {"o": organization_id, "w": warehouse_id, "m": month}
    opening: dict = {}  # группа -> [продажная, НДС, наценка] на начало месяца
    for r in conn.execute(
            "SELECT p.margin_group_id AS grp, sum(t.receipt_amount - t.expense_amount) AS b "
            "FROM reg_stock_totals t JOIN catalog_product p ON p.id = t.product_id "
            "WHERE t.organization_id = %(o)s AND t.warehouse_id = %(w)s AND t.month < %(m)s GROUP BY 1", params):
        opening.setdefault(r["grp"], [Decimal(0)] * 3)[0] = Decimal(r["b"])
    for r in conn.execute(
            "SELECT p.margin_group_id AS grp, "
            "sum(CASE r.kind WHEN 'expense' THEN -r.vat ELSE r.vat END) AS v, "
            "sum(CASE r.kind WHEN 'expense' THEN -r.margin ELSE r.margin END) AS m "
            "FROM reg_retail_movement r JOIN catalog_product p ON p.id = r.product_id "
            "WHERE r.organization_id = %(o)s AND r.warehouse_id = %(w)s AND r.period < %(m)s GROUP BY 1", params):
        o = opening.setdefault(r["grp"], [Decimal(0)] * 3)
        o[1], o[2] = Decimal(r["v"]), Decimal(r["m"])
    rows = conn.execute(
        """
        SELECT r.recorder_id, r.line_no, r.period, r.kind, r.vat, r.margin, s.amount AS retail,
               p.margin_group_id AS grp,
               coalesce(CASE WHEN l.vat_rate_id IS NOT NULL THEN coalesce(lr.percent, 0) END,
                        CASE WHEN p.vat_rate_id IS NOT NULL THEN coalesce(pr.percent, 0) END,
                        dr.percent, 0) AS percent
        FROM reg_retail_movement r
        JOIN reg_stock_movement s ON s.recorder_id = r.recorder_id AND s.line_no = r.line_no
        JOIN catalog_product p ON p.id = r.product_id
        LEFT JOIN document_line l ON l.document_id = r.recorder_id AND l.line_no = r.line_no
        LEFT JOIN catalog_vat_rate lr ON lr.id = l.vat_rate_id
        LEFT JOIN catalog_vat_rate pr ON pr.id = p.vat_rate_id
        LEFT JOIN catalog_vat_rate dr ON dr.is_default
        WHERE r.organization_id = %(o)s AND r.warehouse_id = %(w)s AND r.period >= %(m)s
        ORDER BY r.period, r.recorder_id, r.line_no
        """, params).fetchall()
    groups: dict = {}
    for r in rows:
        groups.setdefault(r["grp"], []).append(r)
    updates = []
    for grp, grp_rows in groups.items():
        b0, v0, m0 = opening.get(grp, [Decimal(0)] * 3)
        updates += _retail_group(grp_rows, b0, v0, m0, org["margin_includes_vat"], org["vat_payer"], decimals)
    if updates:
        with conn.cursor() as cur:
            cur.executemany("UPDATE reg_retail_movement SET vat = %s, margin = %s "
                            "WHERE recorder_id = %s AND line_no = %s", updates)


def _retail_group(rows, b0: Decimal, v0: Decimal, m0: Decimal, includes_vat: bool, payer: bool,
                  decimals: int) -> list[tuple]:
    """Месяц за месяцем по одной группе склада: НДС и наценка строк расхода. Возвращает изменения."""
    unit = Decimal(1).scaleb(-decimals)
    by_month: dict[date, list] = {}
    for r in rows:
        by_month.setdefault(_first_of_month(r["period"]), []).append(r)
    updates = []
    for m in sorted(by_month):
        incoming = [r for r in by_month[m] if r["kind"] != EXPENSE]
        out = [r for r in by_month[m] if r["kind"] == EXPENSE]
        bt = b0 + sum((r["retail"] for r in incoming), Decimal(0))
        vt = v0 + sum((r["vat"] for r in incoming), Decimal(0))
        mt = m0 + sum((r["margin"] for r in incoming), Decimal(0))
        weights = [r["retail"] for r in out]
        b_out = sum(weights, Decimal(0))
        sold_all = bool(out) and bt - b_out == 0
        if not out:
            vats, margins = [], []
        elif includes_vat:
            total = vt + mt if sold_all else _ratio(b_out * (vt + mt), bt, unit)
            v_out = vt if sold_all else _ratio(b_out * vt, bt, unit)
            vats = distribute(v_out, weights, decimals)
            margins = distribute(total - v_out, weights, decimals)
        else:
            if sold_all:
                vats = distribute(vt, weights, decimals)
            else:
                vats = [(r["retail"] * (r["percent"] if payer else 0) / (100 + (r["percent"] if payer else 0)))
                        .quantize(unit, rounding=ROUND_HALF_UP) for r in out]
            net = [w - v for w, v in zip(weights, vats)]
            m_out = mt if sold_all else _ratio(sum(net, Decimal(0)) * mt, bt - vt, unit)
            margins = distribute(m_out, net, decimals)
        for r, v, mg in zip(out, vats, margins):
            if v != r["vat"] or mg != r["margin"]:
                updates.append((v, mg, r["recorder_id"], r["line_no"]))
        b0 = bt - b_out
        v0 = vt - sum(vats, Decimal(0))
        m0 = mt - sum(margins, Decimal(0))
    return updates


def _ratio(numerator: Decimal, denominator: Decimal, unit: Decimal) -> Decimal:
    if denominator == 0:
        return Decimal(0).quantize(unit)
    return (numerator / denominator).quantize(unit, rounding=ROUND_HALF_UP)


def retail_balances(conn, on: date | None = None, organization_id: int | None = None,
                    warehouse_id: int | None = None) -> list[dict]:
    """Розница: по складам и группам наценки организаций «по цене продажи» на конец дня on (None — все движения):
    продажная стоимость, НДС в ней, торговая наценка и себестоимость (= стоимость − НДС − наценка)."""
    limit = _limit(on, END_OF_DAY)
    rows = conn.execute(
        """
        SELECT s.organization_id, s.warehouse_id, p.margin_group_id,
               sum(CASE s.movement WHEN 'receipt' THEN s.amount ELSE -s.amount END) AS retail,
               sum(CASE r.kind WHEN 'expense' THEN -r.vat ELSE r.vat END) AS vat,
               sum(CASE r.kind WHEN 'expense' THEN -r.margin ELSE r.margin END) AS margin
        FROM reg_retail_movement r
        JOIN reg_stock_movement s ON s.recorder_id = r.recorder_id AND s.line_no = r.line_no
        JOIN catalog_product p ON p.id = r.product_id
        WHERE (%(lim)s::date IS NULL OR r.period < %(lim)s)
          AND (%(o)s::bigint IS NULL OR r.organization_id = %(o)s)
          AND (%(w)s::bigint IS NULL OR r.warehouse_id = %(w)s)
        GROUP BY 1, 2, 3 ORDER BY 1, 2, 3 NULLS FIRST
        """, {"lim": limit, "o": organization_id, "w": warehouse_id}).fetchall()
    result = []
    for r in rows:
        if r["retail"] or r["vat"] or r["margin"]:
            r["cost"] = r["retail"] - r["vat"] - r["margin"]
            result.append(r)
    return result


def _fifo_opening(conn, key: Key, since: date, qty: Decimal, amt: Decimal) -> list[list]:
    """Партии ФИФО на начало дня since: последние по времени приходы, покрывающие остаток.

    Самая ранняя из них может быть израсходована частично; её стоимость = стоимость остатка
    минус стоимость остальных (целых) партий — так она точно совпадает с итогами регистра.
    """
    if qty <= 0:
        return []
    layers = []
    covered = Decimal(0)
    with conn.cursor(name="fifo_opening") as cur:  # читаем с конца, пока не покроем остаток
        cur.execute(
            "SELECT m.quantity, m.amount FROM reg_stock_movement m JOIN document d ON d.id = m.recorder_id "
            "WHERE m.organization_id = %s AND m.warehouse_id = %s AND m.product_id = %s "
            "AND m.period < %s AND m.movement = 'receipt' "
            "ORDER BY m.period DESC, d.day_order DESC, m.line_no DESC", (*key, since))
        for r in cur:
            if covered + r["quantity"] >= qty:
                rest = qty - covered
                full_amount = sum((a for _, a in layers), Decimal(0))
                layers.append([rest, amt - full_amount])
                break
            layers.append([r["quantity"], r["amount"]])
            covered += r["quantity"]
    layers.reverse()
    return layers


def _fifo_take(layers: list[list], quantity: Decimal, unit: Decimal) -> Decimal:
    """Списывает quantity из самых ранних партий; возвращает их стоимость."""
    cost = Decimal(0)
    while quantity > 0 and layers:
        layer = layers[0]
        if quantity >= layer[0]:  # партия целиком
            cost += layer[1]
            quantity -= layer[0]
            layers.pop(0)
        else:
            part = (layer[1] * quantity / layer[0]).quantize(unit, rounding=ROUND_HALF_UP)
            layer[0] -= quantity
            layer[1] -= part
            cost += part
            quantity = 0
    return cost


def _money_decimals(conn) -> int:
    row = conn.execute("SELECT c.decimals FROM catalog_currency c JOIN settings s "
                       "ON s.key = 'base_currency' AND s.value = c.code").fetchone()
    return row["decimals"] if row else 2


def _opening(conn, key: Key, since: date) -> tuple[Decimal, Decimal]:
    """Остаток (количество, стоимость) сочетания на начало дня since."""
    row = conn.execute(
        """
        SELECT coalesce((SELECT sum(receipt - expense) FROM reg_stock_totals
                         WHERE organization_id = %(o)s AND warehouse_id = %(w)s AND product_id = %(p)s
                           AND month < %(m)s), 0)
             + coalesce((SELECT sum(CASE movement WHEN 'receipt' THEN quantity ELSE -quantity END)
                         FROM reg_stock_movement
                         WHERE organization_id = %(o)s AND warehouse_id = %(w)s AND product_id = %(p)s
                           AND period >= %(m)s AND period < %(s)s), 0) AS qty,
               coalesce((SELECT sum(receipt_amount - expense_amount) FROM reg_stock_totals
                         WHERE organization_id = %(o)s AND warehouse_id = %(w)s AND product_id = %(p)s
                           AND month < %(m)s), 0)
             + coalesce((SELECT sum(CASE movement WHEN 'receipt' THEN amount ELSE -amount END)
                         FROM reg_stock_movement
                         WHERE organization_id = %(o)s AND warehouse_id = %(w)s AND product_id = %(p)s
                           AND period >= %(m)s AND period < %(s)s), 0) AS amt
        """, {"o": key[0], "w": key[1], "p": key[2], "m": _first_of_month(since), "s": since}).fetchone()
    return Decimal(row["qty"]), Decimal(row["amt"])


def check_no_negative(conn, affected: dict[Key, date]) -> None:
    """Проверяет, что остаток не уходит в минус ни после одного документа, начиная с дня `since`.

    Для каждого сочетания (организация, склад, товар): остаток на начало дня `since` берётся
    из итогов по месяцам и движений текущего месяца, затем идём по документам с этого дня
    в порядке «день, номер в дне». Читаются только движения с дня `since`,
    поэтому проведение текущим днём проверяется быстро при любой длине истории.
    Вызывающий код должен заранее заблокировать сочетания через lock_dims.
    """
    if not affected:
        return
    keys = list(affected)
    orgs, whs, prs = _arrays(keys)
    rows = conn.execute(
        """
        WITH dims(organization_id, warehouse_id, product_id, since) AS (
            SELECT * FROM unnest(%s::bigint[], %s::bigint[], %s::bigint[], %s::date[])
        ),
        opening AS MATERIALIZED (  -- считать один раз на сочетание, а не на каждую строку
            SELECT d.organization_id, d.warehouse_id, d.product_id, d.since,
                   coalesce((SELECT sum(t.receipt - t.expense) FROM reg_stock_totals t
                             WHERE t.organization_id = d.organization_id
                               AND t.warehouse_id = d.warehouse_id AND t.product_id = d.product_id
                               AND t.month < date_trunc('month', d.since)::date), 0)
                 + coalesce((SELECT sum(CASE m.movement WHEN 'receipt' THEN m.quantity
                                                        ELSE -m.quantity END)
                             FROM reg_stock_movement m
                             WHERE m.organization_id = d.organization_id
                               AND m.warehouse_id = d.warehouse_id AND m.product_id = d.product_id
                               AND m.period >= date_trunc('month', d.since)::date
                               AND m.period < d.since), 0) AS balance
            FROM dims d
        ),
        per_doc AS (
            SELECT m.organization_id, m.warehouse_id, m.product_id, m.period, doc.day_order, m.recorder_id,
                   sum(CASE m.movement WHEN 'receipt' THEN m.quantity ELSE -m.quantity END) AS delta
            FROM dims d
            JOIN reg_stock_movement m ON m.organization_id = d.organization_id
                 AND m.warehouse_id = d.warehouse_id
                 AND m.product_id = d.product_id AND m.period >= d.since
            JOIN document doc ON doc.id = m.recorder_id
            GROUP BY 1, 2, 3, 4, 5, 6
        ),
        running AS (
            SELECT p.*, o.balance + sum(p.delta) OVER (
                       PARTITION BY p.organization_id, p.warehouse_id, p.product_id
                       ORDER BY p.period, p.day_order) AS balance
            FROM per_doc p JOIN opening o USING (organization_id, warehouse_id, product_id)
        )
        SELECT DISTINCT ON (r.organization_id, r.warehouse_id, r.product_id)
               og.name AS organization, w.name AS warehouse, pr.name AS product, r.period, r.balance,
               doc.doc_type, doc.number, doc.day_order
        FROM running r
        JOIN document doc ON doc.id = r.recorder_id
        JOIN catalog_organization og ON og.id = r.organization_id
        JOIN catalog_warehouse w ON w.id = r.warehouse_id
        JOIN catalog_product pr ON pr.id = r.product_id
        WHERE r.balance < 0
        ORDER BY r.organization_id, r.warehouse_id, r.product_id, r.period, r.day_order
        """,
        (orgs, whs, prs, [affected[k] for k in keys]),
    ).fetchall()
    if rows:
        raise NegativeBalanceError(rows)


# --- Чтение остатков и оборотов -----------------------------------------------------------

def _first_of_month(d: date) -> date:
    return d.replace(day=1)


def _next_month_start(d: date) -> date:
    """Первое число месяца, который начинается не раньше d."""
    if d.day == 1:
        return d
    return (d.replace(day=28) + timedelta(days=4)).replace(day=1)


def _range_sums(conn, start: date | None, stop: date | None, filters: dict) -> dict:
    """Приход и расход за дни [start, stop) по сочетаниям (организация, склад, товар).

    None означает «без ограничения». Полные месяцы берутся из итогов,
    неполные края — из движений. filters: organization_id, warehouse_id, product_id (или None).
    """
    # В запрос попадают только заданные отборы, чтобы база могла использовать индексы.
    params = {k: v for k, v in filters.items() if v is not None}
    dims_filter = " AND ".join([f"{k} = %({k})s" for k in params] or ["true"])
    parts = []

    m_from = None if start is None else _next_month_start(start)
    m_to = None if stop is None else _first_of_month(stop)

    if m_from is None or m_to is None or m_from < m_to:
        # Полные месяцы из итогов.
        params.update(tf=m_from, tt=m_to)
        parts.append(
            "SELECT organization_id, warehouse_id, product_id, receipt, expense, receipt_amount, expense_amount "
            "FROM reg_stock_totals "
            f"WHERE {dims_filter}"
            + ("" if m_from is None else " AND month >= %(tf)s")
            + ("" if m_to is None else " AND month < %(tt)s")
        )
        # Края: [start, m_from) и [m_to, stop).
        edges = []
        if start is not None:
            edges.append((start, m_from))
        if stop is not None:
            edges.append((m_to, stop))
    else:
        edges = [(start, stop)]  # весь диапазон внутри одного месяца

    for i, (a, b) in enumerate(edges):
        if a is not None and b is not None and a >= b:
            continue
        params[f"a{i}"], params[f"b{i}"] = a, b
        parts.append(
            "SELECT organization_id, warehouse_id, product_id, "
            "CASE movement WHEN 'receipt' THEN quantity ELSE 0 END, "
            "CASE movement WHEN 'expense' THEN quantity ELSE 0 END, "
            "CASE movement WHEN 'receipt' THEN amount ELSE 0 END, "
            "CASE movement WHEN 'expense' THEN amount ELSE 0 END FROM reg_stock_movement "
            f"WHERE {dims_filter}"
            + ("" if a is None else f" AND period >= %(a{i})s")
            + ("" if b is None else f" AND period < %(b{i})s")
        )

    if not parts:
        return {}
    rows = conn.execute(
        "SELECT organization_id, warehouse_id, product_id, sum(r) AS receipt, sum(e) AS expense, "
        "sum(ra) AS receipt_amount, sum(ea) AS expense_amount "
        f"FROM ({' UNION ALL '.join(parts)}) AS s(organization_id, warehouse_id, product_id, r, e, ra, ea) "
        "GROUP BY 1, 2, 3",
        params,
    ).fetchall()
    return {(r["organization_id"], r["warehouse_id"], r["product_id"]):
            (r["receipt"], r["expense"], r["receipt_amount"], r["expense_amount"]) for r in rows}


def _limit(on: date | None, boundary: str) -> date | None:
    if on is None:
        return None
    if boundary == END_OF_DAY:
        return on + timedelta(days=1)
    if boundary == START_OF_DAY:
        return on
    raise ValueError(f"boundary: ожидается '{END_OF_DAY}' или '{START_OF_DAY}'")


def _row(key: Key, **values) -> dict:
    return {"organization_id": key[0], "warehouse_id": key[1], "product_id": key[2], **values}


def balances(conn, on: date | None = None, boundary: str = END_OF_DAY,
             warehouse_id: int | None = None, product_id: int | None = None,
             organization_id: int | None = None) -> list[dict]:
    """Остатки на дату `on` по организациям, складам и товарам.

    boundary=END_OF_DAY (по умолчанию) — на конец дня, с движениями этого дня;
    boundary=START_OF_DAY — на начало дня, без движений этого дня.
    on=None — с учётом всех движений. Нулевые остатки не выводятся.
    """
    filters = {"organization_id": organization_id, "warehouse_id": warehouse_id, "product_id": product_id}
    sums = _range_sums(conn, None, _limit(on, boundary), filters)
    return [_row(key, balance=r - e, amount=ra - ea)
            for key, (r, e, ra, ea) in sorted(sums.items()) if r - e != 0 or ra - ea != 0]


def balance(conn, warehouse_id: int, product_id: int, on: date | None = None,
            boundary: str = END_OF_DAY, organization_id: int | None = None) -> Decimal:
    """Остаток товара на складе. organization_id=None — сумма по всем организациям."""
    rows = balances(conn, on, boundary, warehouse_id, product_id, organization_id)
    return sum((r["balance"] for r in rows), Decimal("0"))


def turnovers(conn, start: date, end: date, warehouse_id: int | None = None,
              product_id: int | None = None, organization_id: int | None = None) -> list[dict]:
    """Остатки и обороты за дни с `start` по `end` включительно.

    opening — остаток на начало дня start, closing — на конец дня end.
    """
    filters = {"organization_id": organization_id, "warehouse_id": warehouse_id, "product_id": product_id}
    before = _range_sums(conn, None, start, filters)
    during = _range_sums(conn, start, end + timedelta(days=1), filters)
    result = []
    for key in sorted(set(before) | set(during)):
        br, be, bra, bea = before.get(key, (0, 0, 0, 0))
        r, e, ra, ea = during.get(key, (0, 0, 0, 0))
        opening = Decimal(br) - Decimal(be)
        opening_amount = Decimal(bra) - Decimal(bea)
        row = _row(key, opening=opening, receipt=Decimal(r), expense=Decimal(e), closing=opening + r - e,
                   opening_amount=opening_amount, receipt_amount=Decimal(ra), expense_amount=Decimal(ea),
                   closing_amount=opening_amount + ra - ea)
        if row["opening"] or row["receipt"] or row["expense"] or row["opening_amount"] or row["closing_amount"]:
            result.append(row)
    return result
