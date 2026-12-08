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
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

import psycopg

from . import numbering, register
from .errors import DocumentError, NegativeBalanceError

PURCHASE = "purchase"  # Поступление товаров (от поставщика), контрагент обязателен
SALE = "sale"          # Реализация товаров (покупателю), контрагент обязателен
RECEIPT = "receipt"    # Оприходование товаров (ввод остатков, излишки), без контрагента
ISSUE = "issue"        # Списание товаров (недостача, порча), без контрагента

# Какие виды документов увеличивают остаток, а какие уменьшают.
_INCOMING = {PURCHASE, RECEIPT}
_WITH_COUNTERPARTY = {PURCHASE, SALE}


_UNSET = object()  # «не менять» для необязательных полей при изменении документа


@dataclass(frozen=True)
class Line:
    product_id: int
    quantity: Decimal | int | str


DOC_TYPES = {PURCHASE: "Поступление товаров", SALE: "Реализация товаров",
             RECEIPT: "Оприходование товаров", ISSUE: "Списание товаров"}


def _check_counterparty(doc_type: str, counterparty_id: int | None) -> None:
    if doc_type in _WITH_COUNTERPARTY and counterparty_id is None:
        role = "поставщика" if doc_type == PURCHASE else "покупателя"
        raise DocumentError(f"Укажите {role}: в документе «{DOC_TYPES[doc_type]}» контрагент обязателен")
    if doc_type not in _WITH_COUNTERPARTY and counterparty_id is not None:
        raise DocumentError(f"В документе «{DOC_TYPES[doc_type]}» контрагент не указывается")


def create_document(conn: psycopg.Connection, doc_type: str, number: str | None, doc_date: datetime,
                    warehouse_id: int, lines: list[Line], post: bool = False,
                    organization_id: int | None = None, counterparty_id: int | None = None) -> int:
    """Создаёт документ. Номер присваивается автоматически: КЛ-ПР-000001, КЛ-РС-000001...

    organization_id можно не указывать, только если в базе ровно одна организация.
    counterparty_id — поставщик (поступление) или покупатель (реализация); в этих видах обязателен,
    в оприходовании и списании не указывается.
    Организацию документа после создания изменить нельзя: от неё зависит номер.
    Явный номер (number) — только для служебного использования, например переноса
    документов из другой программы с их старыми номерами. Пользователь номер не вводит.
    """
    if doc_type not in DOC_TYPES:
        raise DocumentError(f"Неизвестный вид документа: {doc_type}")
    _check_counterparty(doc_type, counterparty_id)
    with conn.transaction():
        _check_not_marked(conn, organization=organization_id, warehouse=warehouse_id,
                          counterparty=counterparty_id, products=[ln.product_id for ln in lines])
        register.lock_days(conn, [doc_date.date()])
        org = _organization(conn, organization_id)
        number = (number or "").strip()
        if number:
            numbering.register_number(conn, number)
        else:
            number = numbering.next_number(conn, doc_type, org["prefix"])
        try:
            with conn.transaction():
                doc_id = conn.execute(
                    "INSERT INTO document (doc_type, number, organization_id, counterparty_id, doc_date, "
                    "warehouse_id, day_order) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                    (doc_type, number, org["id"], counterparty_id, doc_date, warehouse_id,
                     _next_order(conn, doc_date.date())),
                ).fetchone()["id"]
        except psycopg.errors.UniqueViolation:
            raise DocumentError(f"Номер «{number}» уже есть у другого документа этого вида") from None
        _write_lines(conn, doc_id, lines)
        if post:
            _post(conn, doc_id)
    return doc_id


def update_document(conn, doc_id: int, *, doc_date: datetime | None = None,
                    warehouse_id: int | None = None, lines: list[Line] | None = None,
                    counterparty_id=_UNSET) -> None:
    """Изменяет документ. Если он проведён — перепроводит.

    При переносе на другой день документ встаёт в конец нового дня,
    а номера в старом дне сдвигаются, чтобы не было пропусков.
    """
    with conn.transaction():
        doc = _lock(conn, doc_id, new_date=doc_date)
        _check_doc_not_marked(doc)
        # Помеченные элементы справочников нельзя выбрать заново; уже выбранные остаются.
        old_products = {r["product_id"] for r in conn.execute(
            "SELECT product_id FROM document_line WHERE document_id = %s", (doc_id,)).fetchall()}
        _check_not_marked(
            conn,
            warehouse=warehouse_id if warehouse_id not in (None, doc["warehouse_id"]) else None,
            counterparty=counterparty_id if counterparty_id not in (_UNSET, None, doc["counterparty_id"]) else None,
            products=[ln.product_id for ln in (lines or []) if ln.product_id not in old_products])
        old_day = doc["doc_day"]
        new_date = doc_date or doc["doc_date"]
        day_order = doc["day_order"]
        if new_date.date() != old_day:
            day_order = _next_order(conn, new_date.date())
        conn.execute(
            "UPDATE document SET doc_date = %s, warehouse_id = %s, day_order = %s WHERE id = %s",
            (new_date, warehouse_id or doc["warehouse_id"], day_order, doc_id),
        )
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
        if lines is not None:
            conn.execute("DELETE FROM document_line WHERE document_id = %s", (doc_id,))
            _write_lines(conn, doc_id, lines)
        if doc["posted"]:
            _post(conn, doc_id)


def post(conn, doc_id: int) -> None:
    """Провести или перепровести документ."""
    with conn.transaction():
        _check_doc_not_marked(_lock(conn, doc_id))
        _post(conn, doc_id)


def set_deletion_mark(conn, doc_id: int, mark: bool) -> None:
    """Пометить документ на удаление или снять пометку.

    Как в 1С: проведённый документ при пометке распроводится (движения удаляются,
    с проверкой остатков). Снятие пометки документ не проводит.
    """
    with conn.transaction():
        doc = _lock(conn, doc_id)
        if mark and doc["posted"]:
            try:
                register.write_movements(conn, doc_id, [])
            except NegativeBalanceError as e:
                raise NegativeBalanceError(
                    e.shortages, f"Документ {doc['number']} нельзя пометить на удаление: "
                                 "при пометке проведение отменяется, а без него не хватит товара.") from None
            conn.execute("UPDATE document SET posted = false WHERE id = %s", (doc_id,))
        conn.execute("UPDATE document SET deletion_mark = %s WHERE id = %s", (mark, doc_id))


def delete_marked_document(conn, doc_id: int) -> None:
    """Удаляет помеченный документ. Номера документов дня сдвигаются без пропусков.

    Номер документа повторно не выдаётся: счётчик нумерации не уменьшается.
    """
    with conn.transaction():
        doc = _lock(conn, doc_id, exclusive_day=True)
        if not doc["deletion_mark"]:
            raise DocumentError("Удалить можно только документ, помеченный на удаление")
        conn.execute("DELETE FROM document WHERE id = %s", (doc_id,))
        conn.execute("UPDATE document SET day_order = day_order - 1 WHERE doc_day = %s AND day_order > %s",
                     (doc["doc_day"], doc["day_order"]))


def unpost(conn, doc_id: int) -> None:
    """Отменить проведение: удалить движения документа."""
    with conn.transaction():
        _lock(conn, doc_id)
        register.write_movements(conn, doc_id, [])
        conn.execute("UPDATE document SET posted = false WHERE id = %s", (doc_id,))


def move_in_day(conn, doc_id: int, position: int) -> None:
    """Ставит документ на место `position` (1 — первый) внутри его дня.

    Остальные документы дня сдвигаются. Если из-за нового порядка какой-либо
    проведённый документ уводит остаток в минус, перестановка отменяется целиком.
    """
    with conn.transaction():
        doc = _lock(conn, doc_id, exclusive_day=True)
        day = doc["doc_day"]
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


def list_documents(conn, start: date, end: date, doc_type: str | None = None) -> list[dict]:
    """Документы за дни с start по end включительно, в порядке «день, номер в дне»."""
    return conn.execute(
        """
        SELECT d.id, d.doc_type, d.number, d.doc_date, d.doc_day, d.day_order, d.posted, d.deletion_mark,
               d.warehouse_id, w.name AS warehouse, d.organization_id, o.name AS organization,
               d.counterparty_id, c.name AS counterparty,
               (SELECT sum(quantity) FROM document_line l WHERE l.document_id = d.id) AS quantity
        FROM document d JOIN catalog_warehouse w ON w.id = d.warehouse_id
        JOIN catalog_organization o ON o.id = d.organization_id
        LEFT JOIN catalog_counterparty c ON c.id = d.counterparty_id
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
        "SELECT line_no, product_id, quantity FROM document_line "
        "WHERE document_id = %s ORDER BY line_no",
        (doc_id,),
    ).fetchall()
    return doc


def _check_doc_not_marked(doc: dict) -> None:
    if doc["deletion_mark"]:
        raise DocumentError(f"Документ {doc['number']} помечен на удаление — сначала снимите пометку")


_MARK_CHECKS = {
    "organization": ("catalog_organization", "Организация"),
    "warehouse": ("catalog_warehouse", "Склад"),
    "counterparty": ("catalog_counterparty", "Контрагент"),
}


def _check_not_marked(conn, organization=None, warehouse=None, counterparty=None, products=()) -> None:
    """Помеченные на удаление элементы справочников нельзя выбирать в документах."""
    for kind, value in (("organization", organization), ("warehouse", warehouse),
                        ("counterparty", counterparty)):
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
            "INSERT INTO document_line (document_id, line_no, product_id, quantity) "
            "VALUES (%s, %s, %s, %s)",
            [(doc_id, i, ln.product_id, Decimal(str(ln.quantity))) for i, ln in enumerate(lines, 1)],
        )


def _post(conn, doc_id: int) -> None:
    """Обработка проведения: строки документа -> движения регистра."""
    doc = get_document(conn, doc_id)
    kind = register.RECEIPT if doc["doc_type"] in _INCOMING else register.EXPENSE
    movements = [
        register.Movement(kind, doc["doc_day"], doc["organization_id"], doc["warehouse_id"],
                          ln["product_id"], ln["quantity"])
        for ln in doc["lines"]
    ]
    register.write_movements(conn, doc_id, movements)
    conn.execute("UPDATE document SET posted = true WHERE id = %s", (doc_id,))
