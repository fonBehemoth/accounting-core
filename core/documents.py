"""Документы «Приход товаров» и «Расход товаров» и их проведение.

Жизненный цикл как в 1С:
- записать (черновик, движений нет);
- провести — сформировать движения регистра «Остатки товаров»;
- перепровести — заново сформировать движения (старые удаляются целиком);
- отменить проведение — удалить движения;
- изменить проведённый документ — он перепроводится в той же транзакции.

Порядок документов внутри дня — явный номер day_order (1, 2, 3...). Новый документ
встаёт в конец своего дня; перенос на другой день — в конец нового дня. Номер можно
поменять вручную функцией move_in_day. Время в дате документа на порядок не влияет.

Любая ошибка (например, нехватка товара) откатывает операцию целиком.

Порядок блокировок (чтобы не было взаимоблокировок): дни -> строка документа -> сочетания
организация+склад+товар.
"""
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal

import psycopg

from . import currencies, numbering, prices, pricing, register, vat
from .errors import DocumentError, DuplicateDocumentError, NegativeBalanceError

PURCHASE = "purchase"  # Поступление товаров (от поставщика), контрагент обязателен
SALE = "sale"          # Реализация товаров (покупателю), контрагент обязателен
RECEIPT = "receipt"    # Оприходование товаров (ввод остатков, излишки), без контрагента
ISSUE = "issue"        # Списание товаров (недостача, порча), без контрагента
REVALUATION = "revaluation"  # Переоценка товаров в рознице (метод «по цене продажи»)

# Какие виды документов увеличивают остаток, а какие уменьшают.
_INCOMING = {PURCHASE, RECEIPT}
_WITH_COUNTERPARTY = {PURCHASE, SALE}
_WITH_PRICES = {PURCHASE, SALE, RECEIPT}  # в списании цен нет
_WITH_VAT = {PURCHASE, SALE}              # оприходование — без НДС, в основной валюте


_UNSET = object()  # «не менять» для необязательных полей при изменении документа


@dataclass(frozen=True)
class Line:
    product_id: int
    quantity: Decimal | int | str
    # Цена в валюте документа: обязательна в поступлении, реализации и оприходовании;
    # в списании не указывается (себестоимость считает программа).
    price: Decimal | int | str | None = None
    vat_rate_id: int | None = None  # пусто — ставка товара или ставка по умолчанию
    # Только в переоценке: старая цена продажи (price — новая), количество — остаток товара.
    old_price: Decimal | int | str | None = None


DOC_TYPES = {PURCHASE: "Поступление товаров", SALE: "Реализация товаров",
             RECEIPT: "Оприходование товаров", ISSUE: "Списание товаров",
             REVALUATION: "Переоценка товаров"}


def _check_counterparty(doc_type: str, counterparty_id: int | None) -> None:
    if doc_type in _WITH_COUNTERPARTY and counterparty_id is None:
        role = "поставщика" if doc_type == PURCHASE else "покупателя"
        raise DocumentError(f"Укажите {role}: в документе «{DOC_TYPES[doc_type]}» контрагент обязателен")
    if doc_type not in _WITH_COUNTERPARTY and counterparty_id is not None:
        raise DocumentError(f"В документе «{DOC_TYPES[doc_type]}» контрагент не указывается")


def create_document(conn: psycopg.Connection, doc_type: str, number: str | None, doc_date: datetime,
                    warehouse_id: int, lines: list[Line], post: bool = False,
                    organization_id: int | None = None, counterparty_id: int | None = None,
                    currency_id: int | None = None, prices_include_vat: bool | None = None,
                    supplier_doc_number: str | None = None, supplier_doc_date: date | None = None,
                    confirm_duplicate: bool = False, allow_closed: bool = False) -> int:
    """Создаёт документ. Номер присваивается автоматически: КЛ-ПН-2026-000001, КЛ-ВН-2026-000001...

    organization_id можно не указывать, только если в базе ровно одна организация.
    counterparty_id — поставщик (поступление) или покупатель (реализация); в этих видах обязателен,
    в оприходовании и списании не указывается.
    Организацию документа после создания изменить нельзя: от неё зависит номер.
    Явный номер (number) — только для служебного использования, например переноса
    документов из другой программы с их старыми номерами. Пользователь номер не вводит.
    currency_id — валюта документа (по умолчанию основная); prices_include_vat — цены с НДС
    (по умолчанию — как указано у контрагента).
    supplier_doc_number / supplier_doc_date — номер и дата документа поставщика (только поступление);
    если такой номер от этого поставщика уже есть, без confirm_duplicate — DuplicateDocumentError.
    """
    if doc_type not in DOC_TYPES:
        raise DocumentError(f"Неизвестный вид документа: {doc_type}")
    _check_counterparty(doc_type, counterparty_id)
    with conn.transaction():
        _check_not_marked(conn, organization=organization_id, warehouse=warehouse_id,
                          counterparty=counterparty_id, products=[ln.product_id for ln in lines],
                          currency=currency_id)
        if currency_id is None:
            currency_id = currencies.base_currency(conn)["id"]
        if prices_include_vat is None:
            prices_include_vat = bool(counterparty_id) and conn.execute(
                "SELECT prices_include_vat FROM catalog_counterparty WHERE id = %s",
                (counterparty_id,)).fetchone()["prices_include_vat"]
        register.lock_days(conn, [doc_date.date()])
        org = _organization(conn, organization_id)
        _check_closed(conn, [org["id"]], [doc_date.date()], allow_closed)
        number = (number or "").strip()
        if number:
            numbering.register_number(conn, number)
        else:
            number = numbering.next_number(conn, doc_type, org["prefix"], doc_date.year)
        try:
            with conn.transaction():
                doc_id = conn.execute(
                    "INSERT INTO document (doc_type, number, organization_id, counterparty_id, doc_date, "
                    "warehouse_id, day_order, currency_id, prices_include_vat) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                    (doc_type, number, org["id"], counterparty_id, doc_date, warehouse_id,
                     _next_order(conn, doc_date.date()), currency_id, prices_include_vat),
                ).fetchone()["id"]
        except psycopg.errors.UniqueViolation:
            raise DocumentError(f"Номер «{number}» уже есть у другого документа этого вида") from None
        _set_supplier_doc(conn, doc_id, supplier_doc_number, supplier_doc_date, confirm_duplicate)
        _write_lines(conn, doc_id, lines)
        _recalculate(conn, doc_id, check_marks=True)
        if post:
            _post(conn, doc_id)
    return doc_id


def update_document(conn, doc_id: int, *, doc_date: datetime | None = None,
                    warehouse_id: int | None = None, lines: list[Line] | None = None,
                    counterparty_id=_UNSET, currency_id=_UNSET, prices_include_vat=_UNSET,
                    supplier_doc_number=_UNSET, supplier_doc_date=_UNSET, confirm_duplicate: bool = False,
                    allow_closed: bool = False) -> None:
    """Изменяет документ. Если он проведён — перепроводит.

    При переносе на другой день документ встаёт в конец нового дня,
    а номера в старом дне сдвигаются, чтобы не было пропусков.
    """
    with conn.transaction():
        doc = _lock(conn, doc_id, new_date=doc_date)
        _check_doc_not_marked(doc)
        _check_closed(conn, [doc["organization_id"]], [doc["doc_day"]] + ([doc_date.date()] if doc_date else []),
                      allow_closed)
        # Помеченные элементы справочников нельзя выбрать заново; уже выбранные остаются.
        old_products = {r["product_id"] for r in conn.execute(
            "SELECT product_id FROM document_line WHERE document_id = %s", (doc_id,)).fetchall()}
        _check_not_marked(
            conn,
            warehouse=warehouse_id if warehouse_id not in (None, doc["warehouse_id"]) else None,
            counterparty=counterparty_id if counterparty_id not in (_UNSET, None, doc["counterparty_id"]) else None,
            products=[ln.product_id for ln in (lines or []) if ln.product_id not in old_products],
            currency=currency_id if currency_id not in (_UNSET, None, doc["currency_id"]) else None)
        old_day = doc["doc_day"]
        new_date = doc_date or doc["doc_date"]
        day_order = doc["day_order"]
        if new_date.date() != old_day:
            day_order = _next_order(conn, new_date.date())
        conn.execute(
            "UPDATE document SET doc_date = %s, warehouse_id = %s, day_order = %s WHERE id = %s",
            (new_date, warehouse_id or doc["warehouse_id"], day_order, doc_id),
        )
        if new_date.year != doc["doc_date"].year:
            # Перенос в другой год — новый номер этого года; прежний сохраняется в документе.
            org = _organization(conn, doc["organization_id"])
            conn.execute(
                "UPDATE document SET number = %s, previous_number = %s WHERE id = %s",
                (numbering.next_number(conn, doc["doc_type"], org["prefix"], new_date.year),
                 doc["number"], doc_id))
        if new_date.date() != old_day:
            # Сжатие номеров старого дня: относительный порядок не меняется, проверка не нужна.
            conn.execute(
                "UPDATE document SET day_order = day_order - 1 "
                "WHERE doc_day = %s AND day_order > %s",
                (old_day, doc["day_order"]),
            )
        if counterparty_id is not _UNSET:  # None — очистить
            _check_counterparty(doc["doc_type"], counterparty_id)
            conn.execute("UPDATE document SET counterparty_id = %s WHERE id = %s", (counterparty_id, doc_id))
        if currency_id is not _UNSET:
            conn.execute("UPDATE document SET currency_id = %s WHERE id = %s",
                         (currency_id or currencies.base_currency(conn)["id"], doc_id))
        if prices_include_vat is not _UNSET:
            conn.execute("UPDATE document SET prices_include_vat = %s WHERE id = %s",
                         (bool(prices_include_vat), doc_id))
        if _UNSET is not supplier_doc_number or _UNSET is not supplier_doc_date or counterparty_id is not _UNSET:
            new_number = doc["supplier_doc_number"] if supplier_doc_number is _UNSET else supplier_doc_number
            new_date = doc["supplier_doc_date"] if supplier_doc_date is _UNSET else supplier_doc_date
            new_cp = doc["counterparty_id"] if counterparty_id is _UNSET else counterparty_id
            # Ничего не поменялось — повторно не спрашиваем (пользователь уже подтвердил при записи).
            unchanged = ((new_number or "").strip() == (doc["supplier_doc_number"] or "")
                         and new_date == doc["supplier_doc_date"] and new_cp == doc["counterparty_id"])
            _set_supplier_doc(conn, doc_id, new_number, new_date, confirm_duplicate or unchanged)
        old_rates = set()
        if lines is not None:
            old_rates = {r["vat_rate_id"] for r in conn.execute(
                "SELECT vat_rate_id FROM document_line WHERE document_id = %s", (doc_id,)).fetchall()}
            conn.execute("DELETE FROM document_line WHERE document_id = %s", (doc_id,))
            _write_lines(conn, doc_id, lines)
        _recalculate(conn, doc_id, check_marks=lines is not None, keep_rates=old_rates)
        if doc["posted"]:
            _post(conn, doc_id)


def preview(conn, doc_type: str, doc_date: datetime, warehouse_id: int, lines: list[Line],
            organization_id: int | None = None, counterparty_id: int | None = None,
            currency_id: int | None = None, prices_include_vat: bool | None = None) -> dict:
    """Расчёт сумм и НДС без записи: для показа итогов в форме документа до записи.

    Документ создаётся в транзакции, которая затем откатывается, — расчёт тот же, что при записи.
    """
    with conn.transaction(force_rollback=True):
        doc_id = create_document(conn, doc_type, None, doc_date, warehouse_id, lines,
                                 organization_id=organization_id, counterparty_id=counterparty_id,
                                 currency_id=currency_id, prices_include_vat=prices_include_vat,
                                 confirm_duplicate=True, allow_closed=True)  # только расчёт, без записи
        doc = get_document(conn, doc_id)
    doc["id"], doc["number"] = None, ""
    return doc


def post(conn, doc_id: int, allow_closed: bool = False) -> None:
    """Провести или перепровести документ."""
    with conn.transaction():
        doc = _lock(conn, doc_id)
        _check_doc_not_marked(doc)
        _check_closed(conn, [doc["organization_id"]], [doc["doc_day"]], allow_closed)
        _post(conn, doc_id)


def set_deletion_mark(conn, doc_id: int, mark: bool, allow_closed: bool = False) -> None:
    """Пометить документ на удаление или снять пометку.

    Как в 1С: проведённый документ при пометке распроводится (движения удаляются,
    с проверкой остатков). Снятие пометки документ не проводит.
    """
    with conn.transaction():
        doc = _lock(conn, doc_id)
        _check_closed(conn, [doc["organization_id"]], [doc["doc_day"]], allow_closed)
        if mark and doc["posted"]:
            try:
                register.write_movements(conn, doc_id, [])
            except NegativeBalanceError as e:
                raise NegativeBalanceError(
                    e.shortages, f"Документ {doc['number']} нельзя пометить на удаление: "
                                 "при пометке проведение отменяется, а без него не хватит товара.") from None
            conn.execute("UPDATE document SET posted = false WHERE id = %s", (doc_id,))
        conn.execute("UPDATE document SET deletion_mark = %s WHERE id = %s", (mark, doc_id))


def delete_marked_document(conn, doc_id: int, allow_closed: bool = False) -> None:
    """Удаляет помеченный документ. Номера документов дня сдвигаются без пропусков.

    Номер документа повторно не выдаётся: счётчик нумерации не уменьшается.
    """
    with conn.transaction():
        doc = _lock(conn, doc_id, exclusive_day=True)
        if not doc["deletion_mark"]:
            raise DocumentError("Удалить можно только документ, помеченный на удаление")
        _check_closed(conn, [doc["organization_id"]], [doc["doc_day"]], allow_closed)
        conn.execute("DELETE FROM document WHERE id = %s", (doc_id,))
        conn.execute("UPDATE document SET day_order = day_order - 1 WHERE doc_day = %s AND day_order > %s",
                     (doc["doc_day"], doc["day_order"]))


def unpost(conn, doc_id: int, allow_closed: bool = False) -> None:
    """Отменить проведение: удалить движения документа."""
    with conn.transaction():
        doc = _lock(conn, doc_id)
        _check_closed(conn, [doc["organization_id"]], [doc["doc_day"]], allow_closed)
        register.write_movements(conn, doc_id, [])
        conn.execute("UPDATE document SET posted = false WHERE id = %s", (doc_id,))


def move_in_day(conn, doc_id: int, position: int, allow_closed: bool = False) -> None:
    """Ставит документ на место `position` (1 — первый) внутри его дня.

    Остальные документы дня сдвигаются. Если из-за нового порядка какой-либо
    проведённый документ уводит остаток в минус, перестановка отменяется целиком.
    """
    with conn.transaction():
        doc = _lock(conn, doc_id, exclusive_day=True)
        day = doc["doc_day"]
        # Порядок в дне влияет на документы всех организаций этого дня.
        _check_closed(conn, [r["organization_id"] for r in conn.execute(
            "SELECT DISTINCT organization_id FROM document WHERE doc_day = %s", (day,)).fetchall()],
            [day], allow_closed)
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM document WHERE doc_day = %s ORDER BY day_order", (day,)).fetchall()]
        if not 1 <= position <= len(ids):
            raise DocumentError(f"Позиция {position} вне диапазона 1..{len(ids)} для дня {day:%d.%m.%Y}")
        ids.remove(doc_id)
        ids.insert(position - 1, doc_id)
        conn.execute("SET CONSTRAINTS document_day_order_uq DEFERRED")
        conn.execute(
            "UPDATE document d SET day_order = n.ord "
            "FROM unnest(%s::bigint[]) WITH ORDINALITY AS n(id, ord) WHERE d.id = n.id",
            (ids,),
        )
        conn.execute("SET CONSTRAINTS document_day_order_uq IMMEDIATE")

        # Перепроверяем все пары склад+товар, по которым есть движения в этом дне.
        dims = conn.execute(
            "SELECT DISTINCT organization_id, warehouse_id, product_id FROM reg_stock_movement "
            "WHERE period = %s",
            (day,),
        ).fetchall()
        affected = {(r["organization_id"], r["warehouse_id"], r["product_id"]): day for r in dims}
        register.lock_dims(conn, affected)
        register.check_no_negative(conn, affected)
        register.recalc_costs(conn, affected)  # средняя себестоимость зависит от порядка в дне


def list_documents(conn, start: date, end: date, doc_type: str | None = None) -> list[dict]:
    """Документы за дни с start по end включительно, в порядке «день, номер в дне»."""
    return conn.execute(
        """
        SELECT d.id, d.doc_type, d.number, d.previous_number, d.doc_date, d.doc_day, d.day_order, d.posted, d.deletion_mark,
               d.warehouse_id, w.name AS warehouse, d.organization_id, o.name AS organization,
               d.counterparty_id, c.name AS counterparty, d.amount, d.vat_amount, cur.code AS currency,
               (SELECT sum(quantity) FROM document_line l WHERE l.document_id = d.id) AS quantity
        FROM document d JOIN catalog_warehouse w ON w.id = d.warehouse_id
        JOIN catalog_organization o ON o.id = d.organization_id
        LEFT JOIN catalog_counterparty c ON c.id = d.counterparty_id
        JOIN catalog_currency cur ON cur.id = d.currency_id
        WHERE d.doc_day BETWEEN %s AND %s AND (%s::varchar IS NULL OR d.doc_type = %s)
        ORDER BY d.doc_day, d.day_order
        """,
        (start, end, doc_type, doc_type),
    ).fetchall()


def list_day(conn, day: date) -> list[dict]:
    """Документы дня в порядке номеров."""
    return conn.execute(
        "SELECT id, day_order, doc_type, number, doc_date, posted, deletion_mark FROM document "
        "WHERE doc_day = %s ORDER BY day_order",
        (day,),
    ).fetchall()


def get_document(conn, doc_id: int) -> dict:
    doc = conn.execute("SELECT * FROM document WHERE id = %s", (doc_id,)).fetchone()
    if doc is None:
        raise DocumentError(f"Документ {doc_id} не найден")
    doc["lines"] = conn.execute(
        # cost — себестоимость строки; у организаций «по цене продажи» в регистре продажная стоимость,
        # себестоимость = продажная стоимость − НДС − наценка (retail_value, retail_vat, retail_margin).
        "SELECT l.line_no, l.product_id, l.quantity, l.price, l.old_price, l.vat_rate_id, l.amount, l.vat_amount, "
        "l.net_amount, l.net_base, l.vat_base, m.amount - coalesce(r.vat, 0) - coalesce(r.margin, 0) AS cost, "
        "CASE WHEN r.recorder_id IS NOT NULL THEN m.amount END AS retail_value, "
        "r.vat AS retail_vat, r.margin AS retail_margin, l.loss "
        "FROM document_line l LEFT JOIN reg_stock_movement m "
        "ON m.recorder_id = l.document_id AND m.line_no = l.line_no "
        "LEFT JOIN reg_retail_movement r ON r.recorder_id = l.document_id AND r.line_no = l.line_no "
        "WHERE l.document_id = %s ORDER BY l.line_no",
        (doc_id,),
    ).fetchall()
    return doc


def _set_supplier_doc(conn, doc_id: int, number: str | None, on: date | None, confirm: bool) -> None:
    """Номер и дата документа поставщика (только в поступлении) с проверкой повторного ввода.

    Повтор — тот же поставщик и тот же номер (без учёта регистра и пробелов по краям), в том же году
    по дате документа поставщика (если даты указаны): поставщики часто начинают нумерацию заново с года.
    Помеченные на удаление документы не считаются.
    """
    number = (number or "").strip() or None
    doc = conn.execute("SELECT doc_type, counterparty_id FROM document WHERE id = %s", (doc_id,)).fetchone()
    if doc["doc_type"] != PURCHASE:
        if number or on:
            raise DocumentError("Номер и дата документа поставщика указываются только в поступлении")
        return
    if number and not confirm:
        matches = conn.execute(
            "SELECT id, number, doc_date, supplier_doc_number, supplier_doc_date FROM document "
            "WHERE doc_type = 'purchase' AND id <> %s AND counterparty_id = %s AND NOT deletion_mark "
            "AND upper(supplier_doc_number) = upper(%s) "
            "AND (%s::date IS NULL OR supplier_doc_date IS NULL "
            "     OR extract(year FROM supplier_doc_date) = extract(year FROM %s::date)) "
            "ORDER BY doc_date LIMIT 5", (doc_id, doc["counterparty_id"], number, on, on)).fetchall()
        if matches:
            raise DuplicateDocumentError(matches)
    conn.execute("UPDATE document SET supplier_doc_number = %s, supplier_doc_date = %s WHERE id = %s",
                 (number, on, doc_id))


class ClosedPeriodError(DocumentError):
    """Изменение в закрытом периоде без права."""


def _check_closed(conn, organization_ids, days, allow_closed: bool) -> None:
    """Дата запрета изменения: документы организации по closed_until включительно меняются
    только с правом «Изменение в закрытом периоде» (allow_closed)."""
    if allow_closed:
        return
    for o in conn.execute("SELECT name, closed_until FROM catalog_organization WHERE id = ANY(%s) "
                          "AND closed_until IS NOT NULL", (list(organization_ids),)).fetchall():
        if any(d <= o["closed_until"] for d in days):
            raise ClosedPeriodError(
                f"Период организации «{o['name']}» закрыт по {o['closed_until']:%d.%m.%Y}: документы по эту дату "
                "менять, проводить и удалять нельзя. Нужно право «Изменение в закрытом периоде» "
                "(обычно у главного бухгалтера)")


def _check_doc_not_marked(doc: dict) -> None:
    if doc["deletion_mark"]:
        raise DocumentError(f"Документ {doc['number']} помечен на удаление — сначала снимите пометку")


_MARK_CHECKS = {
    "organization": ("catalog_organization", "Организация"),
    "warehouse": ("catalog_warehouse", "Склад"),
    "counterparty": ("catalog_counterparty", "Контрагент"),
    "currency": ("catalog_currency", "Валюта"),
}


def _check_not_marked(conn, organization=None, warehouse=None, counterparty=None, products=(),
                      currency=None) -> None:
    """Помеченные на удаление элементы справочников нельзя выбирать в документах."""
    for kind, value in (("organization", organization), ("warehouse", warehouse),
                        ("counterparty", counterparty), ("currency", currency)):
        if value is None:
            continue
        table, title = _MARK_CHECKS[kind]
        row = conn.execute(f"SELECT name FROM {table} WHERE id = %s AND deletion_mark", (value,)).fetchone()
        if row:
            raise DocumentError(f"{title} «{row['name']}» помечен(а) на удаление — выберите другой элемент")
    if products:
        rows = conn.execute("SELECT name FROM catalog_product WHERE id = ANY(%s) AND deletion_mark ORDER BY name",
                            (list(products),)).fetchall()
        if rows:
            names = ", ".join(f"«{r['name']}»" for r in rows)
            raise DocumentError(f"Товар {names} помечен на удаление — выберите другой товар")


def _organization(conn, organization_id: int | None) -> dict:
    if organization_id is None:
        rows = conn.execute(
            "SELECT id, prefix FROM catalog_organization WHERE NOT deletion_mark ORDER BY id LIMIT 2 FOR SHARE"
        ).fetchall()
        if len(rows) != 1:
            raise DocumentError("Укажите организацию документа" if rows
                                else "Сначала заполните справочник «Организации»")
        return rows[0]
    row = conn.execute("SELECT id, prefix FROM catalog_organization WHERE id = %s FOR SHARE",
                       (organization_id,)).fetchone()
    if row is None:
        raise DocumentError(f"Организация {organization_id} не найдена")
    return row


def _next_order(conn, day: date) -> int:
    return conn.execute(
        "SELECT coalesce(max(day_order), 0) + 1 AS n FROM document WHERE doc_day = %s", (day,)
    ).fetchone()["n"]


def _lock(conn, doc_id: int, new_date: datetime | None = None, exclusive_day: bool = False) -> dict:
    """Блокирует день документа (и новый день при переносе), затем сам документ.

    Обычное проведение берёт день в общем режиме: разные документы одного дня
    проводятся параллельно. Перестановка и перенос на другой день — в исключительном.
    """
    while True:
        row = conn.execute("SELECT doc_day FROM document WHERE id = %s", (doc_id,)).fetchone()
        if row is None:
            raise DocumentError(f"Документ {doc_id} не найден")
        days = {row["doc_day"]}
        if new_date is not None:
            days.add(new_date.date())
        exclusive = exclusive_day or len(days) > 1
        register.lock_days(conn, days, shared=not exclusive)
        doc = conn.execute("SELECT * FROM document WHERE id = %s FOR UPDATE", (doc_id,)).fetchone()
        if doc["doc_day"] == row["doc_day"]:
            return doc
        # День изменился, пока ждали блокировку (редкий случай) — блокируем заново.
        # Взятые блокировки снимутся в конце транзакции; лишние не мешают.


def _write_lines(conn, doc_id: int, lines: list[Line]) -> None:
    if not lines:
        raise DocumentError("В документе нет строк")
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO document_line (document_id, line_no, product_id, quantity, price, vat_rate_id, "
            "old_price) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [(doc_id, i, ln.product_id, Decimal(str(ln.quantity)),
              None if ln.price is None else Decimal(str(ln.price)), ln.vat_rate_id,
              None if ln.old_price is None else Decimal(str(ln.old_price)))
             for i, ln in enumerate(lines, 1)],
        )


def _recalculate(conn, doc_id: int, check_marks: bool = False, keep_rates=frozenset()) -> None:
    """Проверяет цены и ставки НДС и пересчитывает суммы документа (см. core/pricing.py).

    Курс валюты берётся на дату документа и сохраняется в документе.
    check_marks — проверять пометку на удаление у вновь выбранных ставок (keep_rates — уже
    выбранные раньше, их пометка не мешает).
    """
    doc = conn.execute("SELECT * FROM document WHERE id = %s", (doc_id,)).fetchone()
    lines = conn.execute(
        "SELECT l.line_no, l.product_id, l.quantity, l.price, l.old_price, l.vat_rate_id, "
        "p.vat_rate_id AS product_rate, p.name "
        "FROM document_line l JOIN catalog_product p ON p.id = l.product_id "
        "WHERE l.document_id = %s ORDER BY l.line_no", (doc_id,)).fetchall()
    kind = doc["doc_type"]
    title = DOC_TYPES[kind]
    if kind == REVALUATION:
        _recalculate_revaluation(conn, doc, lines)
        return
    if any(ln["old_price"] is not None for ln in lines):
        raise DocumentError(f"В документе «{title}» старая цена не указывается")
    if kind not in _WITH_PRICES:
        if any(ln["price"] is not None for ln in lines):
            raise DocumentError(f"В документе «{title}» цена не указывается: себестоимость считает программа")
        conn.execute("UPDATE document SET amount = NULL, vat_amount = NULL, prices_include_vat = false "
                     "WHERE id = %s", (doc_id,))
        return
    for ln in lines:
        if ln["price"] is None:
            raise DocumentError(f"Строка {ln['line_no']} («{ln['name']}»): укажите цену")
    base = currencies.base_currency(conn)
    if kind not in _WITH_VAT:
        if doc["currency_id"] != base["id"]:
            raise DocumentError(f"Документ «{title}» оформляется только в основной валюте ({base['code']})")
        if doc["prices_include_vat"] or any(ln["vat_rate_id"] for ln in lines):
            raise DocumentError(f"В документе «{title}» НДС не указывается")
    day = doc["doc_day"]
    currency = currencies.get_currency(conn, doc["currency_id"])
    rate, multiplicity = currencies.rate_on(conn, currency["id"], day)
    rates = _line_rates(conn, doc, lines, check_marks, keep_rates) if kind in _WITH_VAT else [None] * len(lines)
    result = pricing.calculate(
        [pricing.LineIn(ln["quantity"], ln["price"], r["percent"] if r else None, r["id"] if r else None)
         for ln, r in zip(lines, rates)],
        doc["prices_include_vat"], currency["decimals"], rate, multiplicity, base["decimals"])
    with conn.cursor() as cur:
        cur.executemany(
            "UPDATE document_line SET vat_rate_id = %s, amount = %s, vat_amount = %s, net_amount = %s, "
            "net_base = %s, vat_base = %s WHERE document_id = %s AND line_no = %s",
            [(r["id"] if r else None, o.amount, o.vat_amount, o.net_amount, o.net_base, o.vat_base,
              doc_id, ln["line_no"]) for ln, r, o in zip(lines, rates, result)])
    total_vat = sum(o.vat_amount for o in result)
    total = sum(o.amount for o in result) + (0 if doc["prices_include_vat"] else total_vat)
    conn.execute(
        "UPDATE document SET currency_rate = %s, currency_multiplicity = %s, amount = %s, vat_amount = %s "
        "WHERE id = %s", (rate, multiplicity, total, total_vat, doc_id))


def _recalculate_revaluation(conn, doc, lines) -> None:
    """Переоценка: только организация «по цене продажи», основная валюта, без НДС.
    Сумма строки = количество × (новая цена − старая цена), может быть отрицательной (уценка)."""
    org = conn.execute("SELECT name, cost_method FROM catalog_organization WHERE id = %s",
                       (doc["organization_id"],)).fetchone()
    if org["cost_method"] != "retail":
        raise DocumentError(f"Переоценка нужна только организациям с методом «По цене продажи»; "
                            f"у «{org['name']}» другой метод себестоимости")
    base = currencies.base_currency(conn)
    if doc["currency_id"] != base["id"]:
        raise DocumentError(f"Переоценка оформляется только в основной валюте ({base['code']})")
    if doc["prices_include_vat"] or any(ln["vat_rate_id"] for ln in lines):
        raise DocumentError("В переоценке ставка НДС не указывается: НДС выделяется по ставке товара")
    payer = conn.execute("SELECT vat_payer FROM catalog_organization WHERE id = %s",
                         (doc["organization_id"],)).fetchone()["vat_payer"]
    amounts, losses = [], []
    for ln in lines:
        where = f"Строка {ln['line_no']} («{ln['name']}»)"
        if ln["price"] is None or ln["old_price"] is None:
            raise DocumentError(f"{where}: укажите старую и новую цену")
        if ln["price"] == ln["old_price"]:
            raise DocumentError(f"{where}: новая цена равна старой — строка не нужна")
        amounts.append(pricing.round_money(ln["quantity"] * (ln["price"] - ln["old_price"]), base["decimals"]))
        losses.append(_impairment(conn, doc, ln, payer, base["decimals"]))
    with conn.cursor() as cur:
        cur.executemany(
            "UPDATE document_line SET amount = %s, vat_amount = NULL, net_amount = NULL, net_base = %s, "
            "vat_base = NULL, loss = %s WHERE document_id = %s AND line_no = %s",
            [(a, a, loss, doc["id"], ln["line_no"]) for a, loss, ln in zip(amounts, losses, lines)])
    conn.execute("UPDATE document SET currency_rate = 1, currency_multiplicity = 1, amount = %s, "
                 "vat_amount = NULL WHERE id = %s", (sum(amounts), doc["id"]))


def _impairment(conn, doc, ln, payer: bool, decimals: int) -> Decimal:
    """Уценка ниже себестоимости: потеря от обесценения строки переоценки.

    Себестоимость единицы — средняя закупочная товара на складе организации (по приходам
    до дня переоценки включительно, кроме самой переоценки). Сравнивается с ценой продажи без НДС:
    потеря = количество × (меньшая из себестоимости и старой цены без НДС − новая цена без НДС), если > 0.
    Нет приходов — потеря не считается.
    """
    row = conn.execute(
        "SELECT sum(s.amount - r.vat - r.margin) AS cost, sum(s.quantity) AS qty "
        "FROM reg_retail_movement r JOIN reg_stock_movement s "
        "ON s.recorder_id = r.recorder_id AND s.line_no = r.line_no "
        "WHERE r.kind = 'receipt' AND r.organization_id = %s AND r.warehouse_id = %s AND r.product_id = %s "
        "AND r.period <= %s AND r.recorder_id <> %s",
        (doc["organization_id"], doc["warehouse_id"], ln["product_id"], doc["doc_day"], doc["id"])).fetchone()
    if not row["qty"]:
        return Decimal(0)
    unit_cost = row["cost"] / row["qty"]
    percent = _product_vat_percent(conn, ln["product_id"]) if payer else Decimal(0)
    old_net = ln["old_price"] * 100 / (100 + percent)
    new_net = ln["price"] * 100 / (100 + percent)
    loss = ln["quantity"] * (min(unit_cost, old_net) - new_net)
    return pricing.round_money(max(loss, Decimal(0)), decimals)


def _line_rates(conn, doc, lines, check_marks: bool, keep_rates) -> list[dict]:
    """Ставка НДС каждой строки: указанная, иначе ставка товара, иначе ставка по умолчанию.

    Организация — не плательщик НДС: в реализации всегда «Без НДС».
    """
    payer = conn.execute("SELECT vat_payer FROM catalog_organization WHERE id = %s",
                         (doc["organization_id"],)).fetchone()["vat_payer"]
    selling_without_vat = doc["doc_type"] == SALE and not payer
    default = vat.not_payer_rate(conn) if selling_without_vat else vat.default_rate(conn)
    result = []
    for ln in lines:
        rate_id = ln["vat_rate_id"] or (None if selling_without_vat else ln["product_rate"])
        rate = vat.get_rate(conn, rate_id) if rate_id else default
        where = f"Строка {ln['line_no']} («{ln['name']}»)"
        if rate is None:
            raise DocumentError(f"{where}: укажите ставку НДС")
        if selling_without_vat and rate["kind"] != "not_payer":
            raise DocumentError(f"{where}: организация не плательщик НДС — в реализации ставка «Без НДС»")
        if doc["doc_type"] == SALE and payer and rate["kind"] == "not_payer":
            raise DocumentError(f"{where}: организация плательщик НДС — ставка «{rate['name']}» не подходит")
        try:
            vat.check_usable(rate, doc["doc_day"], check_mark=check_marks and rate["id"] not in keep_rates)
        except vat.VatError as e:
            raise DocumentError(f"{where}: {e}") from None
        result.append(rate)
    return result


def _retail_movement(conn, doc, m: register.Movement, payer: bool) -> register.Movement:
    """Метод «по цене продажи»: товар приходует по цене продажи склада на дату документа (с НДС).

    Наценка прихода = продажная стоимость − НДС в ней − себестоимость. У переоценки вся разница
    продажной стоимости — НДС и наценка. У расхода НДС и наценку распределяет регистр.
    """
    if m.movement == register.EXPENSE:
        return replace(m, retail_vat=Decimal(0), retail_margin=Decimal(0))
    decimals = currencies.base_currency(conn)["decimals"]
    if doc["doc_type"] == REVALUATION:
        retail = m.amount
    else:
        price = prices.sale_price(conn, doc["warehouse_id"], m.product_id, doc["doc_day"],
                                  True if payer else None)
        if price is None:
            name = conn.execute("SELECT name FROM catalog_product WHERE id = %s", (m.product_id,)).fetchone()["name"]
            raise DocumentError(f"Нет цены продажи товара «{name}» на {doc['doc_day']:%d.%m.%Y} в виде цен склада: "
                                "при методе «По цене продажи» товар приходуется по цене продажи")
        retail = pricing.round_money(m.quantity * price["price"], decimals)
    percent = _product_vat_percent(conn, m.product_id) if payer else Decimal(0)
    vat_part = pricing.round_money(retail * percent / (100 + percent), decimals)
    if doc["doc_type"] == REVALUATION:
        # Уценка ниже себестоимости: эта часть — потеря от обесценения, она уменьшает себестоимость
        # остатка, а не наценку: наценка меняется на (разница − НДС + потеря).
        loss = m.retail_loss
        return replace(m, amount=retail, retail_vat=vat_part, retail_margin=retail - vat_part + loss)
    return replace(m, amount=retail, retail_vat=vat_part, retail_margin=retail - vat_part - m.amount)


def _product_vat_percent(conn, product_id: int) -> Decimal:
    row = conn.execute(
        "SELECT coalesce(r.percent, 0) AS percent FROM catalog_vat_rate r WHERE r.id = coalesce("
        "(SELECT vat_rate_id FROM catalog_product WHERE id = %s), "
        "(SELECT id FROM catalog_vat_rate WHERE is_default))", (product_id,)).fetchone()
    return Decimal(row["percent"]) if row else Decimal(0)


def _post(conn, doc_id: int) -> None:
    """Обработка проведения: строки документа -> движения регистра."""
    doc = get_document(conn, doc_id)
    kind = register.RECEIPT if doc["doc_type"] in _INCOMING | {REVALUATION} else register.EXPENSE
    # Стоимость прихода — сумма без НДС в основной валюте. Организация — не плательщик НДС:
    # входящий НДС ей не возмещается и входит в стоимость товара.
    org = conn.execute("SELECT vat_payer, cost_method FROM catalog_organization WHERE id = %s",
                       (doc["organization_id"],)).fetchone()
    payer = org["vat_payer"]
    movements = [
        register.Movement(kind, doc["doc_day"], doc["organization_id"], doc["warehouse_id"],
                          ln["product_id"], Decimal(0) if doc["doc_type"] == REVALUATION else ln["quantity"],
                          None if kind == register.EXPENSE else ln["net_base"] + (0 if payer else ln["vat_base"]))
        for ln in doc["lines"]
    ]
    if org["cost_method"] == "retail":
        if doc["doc_type"] == REVALUATION:  # себестоимость товара могла измениться — потерю считаем заново
            _recalculate(conn, doc_id)
            doc = get_document(conn, doc_id)
            movements = [replace(m, retail_loss=ln["loss"]) for m, ln in zip(movements, doc["lines"])]
        movements = [_retail_movement(conn, doc, m, payer) for m in movements]
    register.write_movements(conn, doc_id, movements)
    conn.execute("UPDATE document SET posted = true WHERE id = %s", (doc_id,))
