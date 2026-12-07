"""Регистр накопления «Остатки товаров» (вид регистра — остатки).

Измерения: склад, товар. Ресурс: количество.
Движение «приход» увеличивает остаток, «расход» уменьшает.

Порядок событий: день документа, затем порядковый номер документа в этом дне
(day_order в таблице document; меняется пользователем вручную).

Хранение:
- reg_stock_movement — движения, по строке на строку документа;
- reg_stock_totals   — итоги по месяцам (приход и расход), ведутся вместе с движениями.
Остаток на дату = итоги полных месяцев до этой даты + движения внутри месяца.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

import psycopg

from .errors import NegativeBalanceError

RECEIPT = "receipt"
EXPENSE = "expense"

END_OF_DAY = "end"      # остаток на конец дня: с движениями этого дня
START_OF_DAY = "start"  # остаток на начало дня: без движений этого дня

# Пространства advisory-блокировок PostgreSQL (первое число пары ключей).
_LOCK_DAY = 1


@dataclass(frozen=True)
class Movement:
    movement: str  # RECEIPT или EXPENSE
    period: date
    warehouse_id: int
    product_id: int
    quantity: Decimal


# --- Блокировки -----------------------------------------------------------------

def lock_days(conn, days, shared: bool = False) -> None:
    """Блокирует дни (порядок документов внутри дня). Всегда раньше блокировок пар."""
    fn = "pg_advisory_xact_lock_shared" if shared else "pg_advisory_xact_lock"
    for day in sorted(set(days)):
        conn.execute(f"SELECT {fn}(%s, %s)", (_LOCK_DAY, day.toordinal()))


def lock_dims(conn, keys) -> None:
    """Блокирует пары (склад, товар) в фиксированном порядке.

    Проведения по одним и тем же складу и товару идут строго по очереди,
    поэтому два пользователя не спишут один и тот же остаток.
    Для пар используется одночисловой ключ — он не пересекается с ключами дней.
    """
    for wh, pr in sorted(set(keys)):
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (wh * 4_000_000_000 + pr,))


# --- Запись движений ----------------------------------------------------------------

def write_movements(conn: psycopg.Connection, recorder_id: int, movements: list[Movement]) -> None:
    """Заменяет набор движений регистратора новым и проверяет остатки.

    Вызывается внутри транзакции документа. Пустой список = отмена проведения.
    При уходе остатка в минус бросает NegativeBalanceError; вызывающий код откатывает транзакцию.
    """
    old = conn.execute(
        "SELECT warehouse_id, product_id, min(period) AS period "
        "FROM reg_stock_movement WHERE recorder_id = %s GROUP BY 1, 2",
        (recorder_id,),
    ).fetchall()

    affected: dict[tuple[int, int], date] = {}
    for r in old:
        affected[(r["warehouse_id"], r["product_id"])] = r["period"]
    for m in movements:
        key = (m.warehouse_id, m.product_id)
        affected[key] = min(affected.get(key, m.period), m.period)

    lock_dims(conn, affected)

    # Старые движения: вычитаем из итогов и удаляем.
    conn.execute(
        """
        UPDATE reg_stock_totals t
        SET receipt = t.receipt - o.receipt, expense = t.expense - o.expense
        FROM (SELECT date_trunc('month', period)::date AS month, warehouse_id, product_id,
                     coalesce(sum(quantity) FILTER (WHERE movement = 'receipt'), 0) AS receipt,
                     coalesce(sum(quantity) FILTER (WHERE movement = 'expense'), 0) AS expense
              FROM reg_stock_movement WHERE recorder_id = %s GROUP BY 1, 2, 3) o
        WHERE t.month = o.month AND t.warehouse_id = o.warehouse_id AND t.product_id = o.product_id
        """,
        (recorder_id,),
    )
    conn.execute("DELETE FROM reg_stock_movement WHERE recorder_id = %s", (recorder_id,))

    # Новые движения: записываем и прибавляем к итогам.
    if movements:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO reg_stock_movement "
                "(recorder_id, line_no, period, movement, warehouse_id, product_id, quantity) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                [
                    (recorder_id, i, m.period, m.movement, m.warehouse_id, m.product_id, m.quantity)
                    for i, m in enumerate(movements, start=1)
                ],
            )
        conn.execute(
            """
            INSERT INTO reg_stock_totals (month, warehouse_id, product_id, receipt, expense)
            SELECT date_trunc('month', period)::date, warehouse_id, product_id,
                   coalesce(sum(quantity) FILTER (WHERE movement = 'receipt'), 0),
                   coalesce(sum(quantity) FILTER (WHERE movement = 'expense'), 0)
            FROM reg_stock_movement WHERE recorder_id = %s GROUP BY 1, 2, 3
            ON CONFLICT (warehouse_id, product_id, month) DO UPDATE
            SET receipt = reg_stock_totals.receipt + excluded.receipt,
                expense = reg_stock_totals.expense + excluded.expense
            """,
            (recorder_id,),
        )
    conn.execute(
        "DELETE FROM reg_stock_totals WHERE receipt = 0 AND expense = 0 "
        "AND (warehouse_id, product_id) IN (SELECT * FROM unnest(%s::bigint[], %s::bigint[]))",
        ([k[0] for k in affected], [k[1] for k in affected]),
    )

    check_no_negative(conn, affected)


def check_no_negative(conn, affected: dict[tuple[int, int], date]) -> None:
    """Проверяет, что остаток не уходит в минус ни после одного документа, начиная с дня `since`.

    Для каждой пары (склад, товар): остаток на начало дня `since` берётся из итогов
    по месяцам и движений текущего месяца, затем идём по документам с этого дня
    в порядке «день, номер в дне». Читаются только движения с дня `since`,
    поэтому проведение текущим днём проверяется быстро при любой длине истории.
    Вызывающий код должен заранее заблокировать пары через lock_dims.
    """
    if not affected:
        return
    keys = list(affected)
    rows = conn.execute(
        """
        WITH dims(warehouse_id, product_id, since) AS (
            SELECT * FROM unnest(%s::bigint[], %s::bigint[], %s::date[])
        ),
        opening AS MATERIALIZED (  -- считать один раз на пару, а не на каждую строку
            SELECT d.warehouse_id, d.product_id, d.since,
                   coalesce((SELECT sum(t.receipt - t.expense) FROM reg_stock_totals t
                             WHERE t.warehouse_id = d.warehouse_id AND t.product_id = d.product_id
                               AND t.month < date_trunc('month', d.since)::date), 0)
                 + coalesce((SELECT sum(CASE m.movement WHEN 'receipt' THEN m.quantity
                                                        ELSE -m.quantity END)
                             FROM reg_stock_movement m
                             WHERE m.warehouse_id = d.warehouse_id AND m.product_id = d.product_id
                               AND m.period >= date_trunc('month', d.since)::date
                               AND m.period < d.since), 0) AS balance
            FROM dims d
        ),
        per_doc AS (
            SELECT m.warehouse_id, m.product_id, m.period, doc.day_order, m.recorder_id,
                   sum(CASE m.movement WHEN 'receipt' THEN m.quantity ELSE -m.quantity END) AS delta
            FROM dims d
            JOIN reg_stock_movement m ON m.warehouse_id = d.warehouse_id
                 AND m.product_id = d.product_id AND m.period >= d.since
            JOIN document doc ON doc.id = m.recorder_id
            GROUP BY 1, 2, 3, 4, 5
        ),
        running AS (
            SELECT p.*, o.balance + sum(p.delta) OVER (
                       PARTITION BY p.warehouse_id, p.product_id
                       ORDER BY p.period, p.day_order) AS balance
            FROM per_doc p JOIN opening o USING (warehouse_id, product_id)
        )
        SELECT DISTINCT ON (r.warehouse_id, r.product_id)
               w.name AS warehouse, pr.name AS product, r.period, r.balance,
               doc.doc_type, doc.number, doc.day_order
        FROM running r
        JOIN document doc ON doc.id = r.recorder_id
        JOIN catalog_warehouse w ON w.id = r.warehouse_id
        JOIN catalog_product pr ON pr.id = r.product_id
        WHERE r.balance < 0
        ORDER BY r.warehouse_id, r.product_id, r.period, r.day_order
        """,
        ([k[0] for k in keys], [k[1] for k in keys], [affected[k] for k in keys]),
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


def _range_sums(conn, start: date | None, stop: date | None,
                warehouse_id: int | None, product_id: int | None) -> dict:
    """Приход и расход за дни [start, stop) по парам (склад, товар).

    None означает «без ограничения». Полные месяцы берутся из итогов,
    неполные края — из движений.
    """
    parts, params = [], {"wh": warehouse_id, "pr": product_id}
    dims_filter = ("(%(wh)s::bigint IS NULL OR warehouse_id = %(wh)s) AND "
                   "(%(pr)s::bigint IS NULL OR product_id = %(pr)s)")

    m_from = None if start is None else _next_month_start(start)
    m_to = None if stop is None else _first_of_month(stop)

    if m_from is None or m_to is None or m_from < m_to:
        # Полные месяцы из итогов.
        params.update(tf=m_from, tt=m_to)
        parts.append(
            "SELECT warehouse_id, product_id, receipt, expense FROM reg_stock_totals "
            f"WHERE {dims_filter} "
            "AND (%(tf)s::date IS NULL OR month >= %(tf)s) AND (%(tt)s::date IS NULL OR month < %(tt)s)"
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
            "SELECT warehouse_id, product_id, "
            "CASE movement WHEN 'receipt' THEN quantity ELSE 0 END, "
            "CASE movement WHEN 'expense' THEN quantity ELSE 0 END FROM reg_stock_movement "
            f"WHERE {dims_filter} "
            f"AND (%(a{i})s::date IS NULL OR period >= %(a{i})s) "
            f"AND (%(b{i})s::date IS NULL OR period < %(b{i})s)"
        )

    if not parts:
        return {}
    rows = conn.execute(
        "SELECT warehouse_id, product_id, sum(r) AS receipt, sum(e) AS expense "
        f"FROM ({' UNION ALL '.join(parts)}) AS s(warehouse_id, product_id, r, e) GROUP BY 1, 2",
        params,
    ).fetchall()
    return {(r["warehouse_id"], r["product_id"]): (r["receipt"], r["expense"]) for r in rows}


def _limit(on: date | None, boundary: str) -> date | None:
    if on is None:
        return None
    if boundary == END_OF_DAY:
        return on + timedelta(days=1)
    if boundary == START_OF_DAY:
        return on
    raise ValueError(f"boundary: ожидается '{END_OF_DAY}' или '{START_OF_DAY}'")


def balances(conn, on: date | None = None, boundary: str = END_OF_DAY,
             warehouse_id: int | None = None, product_id: int | None = None) -> list[dict]:
    """Остатки на дату `on`.

    boundary=END_OF_DAY (по умолчанию) — на конец дня, с движениями этого дня;
    boundary=START_OF_DAY — на начало дня, без движений этого дня.
    on=None — с учётом всех движений. Нулевые остатки не выводятся.
    """
    sums = _range_sums(conn, None, _limit(on, boundary), warehouse_id, product_id)
    return [
        {"warehouse_id": wh, "product_id": pr, "balance": r - e}
        for (wh, pr), (r, e) in sorted(sums.items()) if r - e != 0
    ]


def balance(conn, warehouse_id: int, product_id: int, on: date | None = None,
            boundary: str = END_OF_DAY) -> Decimal:
    rows = balances(conn, on, boundary, warehouse_id, product_id)
    return rows[0]["balance"] if rows else Decimal("0")


def turnovers(conn, start: date, end: date, warehouse_id: int | None = None,
              product_id: int | None = None) -> list[dict]:
    """Остатки и обороты за дни с `start` по `end` включительно.

    opening — остаток на начало дня start, closing — на конец дня end.
    """
    before = _range_sums(conn, None, start, warehouse_id, product_id)
    during = _range_sums(conn, start, end + timedelta(days=1), warehouse_id, product_id)
    result = []
    for key in sorted(set(before) | set(during)):
        br, be = before.get(key, (0, 0))
        r, e = during.get(key, (0, 0))
        opening = Decimal(br) - Decimal(be)
        row = {"warehouse_id": key[0], "product_id": key[1], "opening": opening,
               "receipt": Decimal(r), "expense": Decimal(e), "closing": opening + r - e}
        if row["opening"] or row["receipt"] or row["expense"]:
            result.append(row)
    return result
