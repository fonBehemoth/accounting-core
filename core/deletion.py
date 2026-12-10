"""Пометка на удаление и удаление помеченных объектов (как в 1С).

1. Пользователь помечает объект на удаление (или снимает пометку). Помеченный объект
   остаётся в базе: документ распроводится и не может быть проведён, элемент справочника
   нельзя выбрать в документах.
2. Отдельное действие «Удалить помеченные» удаляет помеченные объекты, на которые никто
   не ссылается. Сначала удаляются документы, затем элементы справочников. Что удалить
   нельзя — остаётся с пометкой, а в отчёте сказано почему.
"""
from . import currencies, documents, prices, vat
from .errors import AccountingError

# вид объекта -> (таблица, название вида, поле с наименованием)
CATALOGS = {
    "organization": ("catalog_organization", "Организация", "name"),
    "counterparty": ("catalog_counterparty", "Контрагент", "name"),
    "warehouse": ("catalog_warehouse", "Склад", "name"),
    "product": ("catalog_product", "Товар", "name"),
    "currency": ("catalog_currency", "Валюта", "name"),
    "vat_rate": ("catalog_vat_rate", "Ставка НДС", "name"),
    "price_kind": ("catalog_price_kind", "Вид цен", "name"),
}
KINDS = set(CATALOGS) | {"document"}

# Где на элемент справочника могут ссылаться документы.
_REFERENCES = {
    "organization": "SELECT d.id FROM document d WHERE d.organization_id = %s",
    "counterparty": "SELECT d.id FROM document d WHERE d.counterparty_id = %s",
    "warehouse": "SELECT d.id FROM document d WHERE d.warehouse_id = %s",
    "product": "SELECT DISTINCT l.document_id AS id FROM document_line l WHERE l.product_id = %s",
    "currency": "SELECT d.id FROM document d WHERE d.currency_id = %s",
    "vat_rate": "SELECT DISTINCT l.document_id AS id FROM document_line l WHERE l.vat_rate_id = %s",
}
# Ссылки из других справочников: вид -> (запрос наименований, как назвать в причине).
_CATALOG_REFERENCES = {
    "vat_rate": ("SELECT name FROM catalog_product WHERE vat_rate_id = %s ORDER BY name", "указана в товарах"),
    "price_kind": ("SELECT name FROM catalog_warehouse WHERE price_kind_id = %s ORDER BY name", "указан у складов"),
}

_TOTALS_COLUMN = {"organization": "organization_id", "warehouse": "warehouse_id", "product": "product_id"}


class DeletionError(AccountingError):
    """Ошибка пометки или удаления."""


def set_mark(conn, kind: str, object_id: int, mark: bool, allow_closed: bool = False) -> None:
    """Пометить объект на удаление (mark=True) или снять пометку (mark=False)."""
    if kind == "document":
        documents.set_deletion_mark(conn, object_id, mark, allow_closed)
        return
    if kind not in CATALOGS:
        raise DeletionError(f"Неизвестный вид объекта: {kind}")
    table, title, _ = CATALOGS[kind]
    if kind == "currency" and mark and currencies.get_currency(conn, object_id)["is_base"]:
        raise DeletionError("Основную валюту нельзя пометить на удаление")
    if kind == "vat_rate" and mark and vat.get_rate(conn, object_id)["is_default"]:
        raise DeletionError("Ставку НДС по умолчанию нельзя пометить на удаление — сначала назначьте другую")
    if kind == "price_kind" and mark and prices.get_kind(conn, object_id)["is_default"]:
        raise DeletionError("Вид цен по умолчанию нельзя пометить на удаление — сначала назначьте другой")
    cur = conn.execute(f"UPDATE {table} SET deletion_mark = %s WHERE id = %s", (mark, object_id))
    if cur.rowcount == 0:
        raise DeletionError(f"{title} {object_id} не найден(а)")


def list_marked(conn) -> list[dict]:
    """Все помеченные на удаление объекты: сначала документы, затем справочники.
    У документов есть doc_type — для проверки прав по виду документа."""
    result = [
        {"kind": "document", "id": r["id"], "title": "Документ", "name": _doc_name(r), "doc_type": r["doc_type"],
         "organization_id": r["organization_id"], "warehouse_id": r["warehouse_id"]}
        for r in conn.execute(
            "SELECT id, doc_type, number, doc_day, organization_id, warehouse_id FROM document WHERE deletion_mark "
            "ORDER BY doc_day, day_order").fetchall()
    ]
    for kind, (table, title, field) in CATALOGS.items():
        result += [
            {"kind": kind, "id": r["id"], "title": title, "name": r[field]}
            for r in conn.execute(f"SELECT id, {field} FROM {table} WHERE deletion_mark ORDER BY {field}").fetchall()
        ]
    return result


def delete_marked(conn, allowed=None, allow_closed: bool = False, on_deleted=None) -> dict:
    """Удаляет помеченные объекты, на которые нет ссылок.

    allowed(obj) -> bool — какие объекты пользователь вправе удалять (по умолчанию все);
    остальные не трогаются и в отчёт не попадают. on_deleted(obj) вызывается в той же
    транзакции, что и удаление (для истории изменений).
    Возвращает {"deleted": [...], "kept": [... + "reason"]}.
    """
    deleted, kept = [], []
    for obj in list_marked(conn):
        if allowed is not None and not allowed(obj):
            continue
        if obj["kind"] == "document":
            try:
                with conn.transaction():
                    documents.delete_marked_document(conn, obj["id"], allow_closed)
                    if on_deleted:
                        on_deleted(obj)
            except documents.ClosedPeriodError as e:
                kept.append({**obj, "reason": str(e)})
                continue
            except documents.DocumentError:
                continue  # пометку успели снять или документ уже удалён
            deleted.append(obj)
            continue
        table, _, _ = CATALOGS[obj["kind"]]
        with conn.transaction():
            # Блокируем элемент, чтобы никто не выбрал его в документе, пока проверяем ссылки.
            row = conn.execute(f"SELECT deletion_mark FROM {table} WHERE id = %s FOR UPDATE",
                               (obj["id"],)).fetchone()
            if row is None or not row["deletion_mark"]:
                continue  # пометку успели снять
            refs = (conn.execute(_REFERENCES[obj["kind"]] + " LIMIT 4", (obj["id"],)).fetchall()
                    if obj["kind"] in _REFERENCES else [])
            if refs:
                kept.append({**obj, "reason": _references_text(conn, [r["id"] for r in refs])})
                continue
            if obj["kind"] in _CATALOG_REFERENCES:
                query, text = _CATALOG_REFERENCES[obj["kind"]]
                names = [r["name"] for r in conn.execute(query + " LIMIT 4", (obj["id"],)).fetchall()]
                if names:
                    more = " и другие" if len(names) > 3 else ""
                    kept.append({**obj, "reason": f"{text}: " + "; ".join(names[:3]) + more})
                    continue
            # Без документов движений нет, в итогах регистра остались только нулевые строки.
            if obj["kind"] in _TOTALS_COLUMN:
                conn.execute(f"DELETE FROM reg_stock_totals WHERE {_TOTALS_COLUMN[obj['kind']]} = %s",
                             (obj["id"],))
            conn.execute(f"DELETE FROM {table} WHERE id = %s", (obj["id"],))
            if on_deleted:
                on_deleted(obj)
            deleted.append(obj)
    return {"deleted": deleted, "kept": kept}


def _doc_name(r) -> str:
    return f"{documents.DOC_TYPES[r['doc_type']]} {r['number']} от {r['doc_day']:%d.%m.%Y}"


def _references_text(conn, doc_ids: list[int]) -> str:
    rows = conn.execute("SELECT id, doc_type, number, doc_day FROM document WHERE id = ANY(%s) "
                        "ORDER BY doc_day, day_order", (doc_ids[:3],)).fetchall()
    names = "; ".join(_doc_name(r) for r in rows)
    more = " и другие" if len(doc_ids) > 3 else ""
    return f"используется в документах: {names}{more}"
