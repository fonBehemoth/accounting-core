"""Справочники «Товары» и «Склады»."""
import psycopg

from .errors import AccountingError

_TABLES = {"product": "catalog_product", "warehouse": "catalog_warehouse"}


class CatalogError(AccountingError):
    """Ошибка в данных справочника."""


def _create(conn: psycopg.Connection, kind: str, code: str, name: str) -> int:
    code, name = _clean(code, name)
    try:
        row = conn.execute(
            f"INSERT INTO {_TABLES[kind]} (code, name) VALUES (%s, %s) RETURNING id",
            (code, name),
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise CatalogError(f"Код «{code}» уже занят") from None
    return row["id"]


def _update(conn, kind: str, item_id: int, code: str, name: str) -> None:
    code, name = _clean(code, name)
    try:
        cur = conn.execute(
            f"UPDATE {_TABLES[kind]} SET code = %s, name = %s WHERE id = %s", (code, name, item_id)
        )
    except psycopg.errors.UniqueViolation:
        raise CatalogError(f"Код «{code}» уже занят") from None
    if cur.rowcount == 0:
        raise CatalogError(f"Элемент {item_id} не найден")


def _list(conn, kind: str) -> list[dict]:
    return conn.execute(
        f"SELECT {_fields(kind)} FROM {_TABLES[kind]} ORDER BY name, code").fetchall()


def _clean(code: str, name: str) -> tuple[str, str]:
    code, name = (code or "").strip(), (name or "").strip()
    if not code or not name:
        raise CatalogError("Код и наименование обязательны")
    return code, name


def create_product(conn, code: str, name: str) -> int:
    return _create(conn, "product", code, name)


def create_warehouse(conn, code: str, name: str) -> int:
    return _create(conn, "warehouse", code, name)


def update_product(conn, product_id: int, code: str, name: str) -> None:
    _update(conn, "product", product_id, code, name)


def update_warehouse(conn, warehouse_id: int, code: str, name: str) -> None:
    _update(conn, "warehouse", warehouse_id, code, name)


def list_products(conn) -> list[dict]:
    return _list(conn, "product")


def list_warehouses(conn) -> list[dict]:
    return _list(conn, "warehouse")


def names(conn) -> dict:
    """Наименования для отчётов: {'product': {id: name}, 'warehouse': {id: name}}."""
    return {kind: {r["id"]: r["name"] for r in _list(conn, kind)} for kind in _TABLES}


def get_item(conn, kind: str, item_id: int) -> dict:
    """Элемент справочника «Товары» (kind='product') или «Склады» (kind='warehouse')."""
    row = conn.execute(f"SELECT {_fields(kind)} FROM {_TABLES[kind]} WHERE id = %s",
                       (item_id,)).fetchone()
    if row is None:
        raise CatalogError(f"Элемент {item_id} не найден")
    return row


def _fields(kind: str) -> str:
    return "id, code, name, deletion_mark" + (", vat_rate_id" if kind == "product" else ", price_kind_id")


def set_product_vat_rate(conn, product_id: int, vat_rate_id: int | None) -> None:
    """Ставка НДС товара по умолчанию (пусто — общая ставка по умолчанию)."""
    if vat_rate_id is not None:
        row = conn.execute("SELECT name, deletion_mark FROM catalog_vat_rate WHERE id = %s",
                           (vat_rate_id,)).fetchone()
        if row is None:
            raise CatalogError(f"Ставка НДС {vat_rate_id} не найдена")
        if row["deletion_mark"]:
            raise CatalogError(f"Ставка НДС «{row['name']}» помечена на удаление")
    if conn.execute("UPDATE catalog_product SET vat_rate_id = %s WHERE id = %s",
                    (vat_rate_id, product_id)).rowcount == 0:
        raise CatalogError(f"Элемент {product_id} не найден")
