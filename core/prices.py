"""Виды цен и цены товаров (продажные цены).

Как в 1С: вид цен («Розничная», «Оптовая»...) — набор цен на товары по датам. Цена, введённая
на дату, действует до следующей даты с ценой этого товара. Цены — в основной валюте.
У склада (магазина) можно указать вид цен, по которым он продаёт; иначе — вид цен по умолчанию.
Из цен программа подставляет цену в реализацию; для метода «по цене продажи» это продажные цены
магазина.
"""
from datetime import date
from decimal import Decimal

import psycopg

from .errors import AccountingError


class PriceError(AccountingError):
    """Ошибка в видах цен или ценах."""


# --- Виды цен -------------------------------------------------------------------------------

def create_kind(conn, name: str, includes_vat: bool = True) -> int:
    name = _name(name)
    try:
        with conn.transaction():
            kind_id = conn.execute(
                "INSERT INTO catalog_price_kind (name, includes_vat, is_default) "
                "VALUES (%s, %s, NOT EXISTS (SELECT 1 FROM catalog_price_kind)) RETURNING id",
                (name, includes_vat)).fetchone()["id"]
    except psycopg.errors.UniqueViolation:
        raise PriceError(f"Вид цен «{name}» уже есть") from None
    return kind_id


def update_kind(conn, kind_id: int, name: str, includes_vat: bool) -> None:
    name = _name(name)
    try:
        with conn.transaction():
            if conn.execute("UPDATE catalog_price_kind SET name = %s, includes_vat = %s WHERE id = %s",
                            (name, includes_vat, kind_id)).rowcount == 0:
                raise PriceError(f"Вид цен {kind_id} не найден")
    except psycopg.errors.UniqueViolation:
        raise PriceError(f"Вид цен «{name}» уже есть") from None


def set_default_kind(conn, kind_id: int) -> None:
    get_kind(conn, kind_id)
    with conn.transaction():
        conn.execute("UPDATE catalog_price_kind SET is_default = false WHERE is_default")
        conn.execute("UPDATE catalog_price_kind SET is_default = true WHERE id = %s", (kind_id,))


def get_kind(conn, kind_id: int) -> dict:
    row = conn.execute("SELECT * FROM catalog_price_kind WHERE id = %s", (kind_id,)).fetchone()
    if row is None:
        raise PriceError(f"Вид цен {kind_id} не найден")
    return row


def list_kinds(conn) -> list[dict]:
    return conn.execute("SELECT * FROM catalog_price_kind ORDER BY is_default DESC, name").fetchall()


def _name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise PriceError("Укажите наименование вида цен")
    return name


# --- Цены -----------------------------------------------------------------------------------

def set_price(conn, kind_id: int, product_id: int, on: date, price) -> None:
    """Вводит или исправляет цену товара на дату."""
    kind = get_kind(conn, kind_id)
    if kind["deletion_mark"]:
        raise PriceError(f"Вид цен «{kind['name']}» помечен на удаление")
    price = Decimal(str(price))
    if price < 0:
        raise PriceError("Цена не может быть отрицательной")
    conn.execute(
        "INSERT INTO product_price (price_kind_id, product_id, price_date, price) VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (price_kind_id, product_id, price_date) DO UPDATE SET price = EXCLUDED.price",
        (kind_id, product_id, on, price))


def delete_price(conn, kind_id: int, product_id: int, on: date) -> None:
    if conn.execute("DELETE FROM product_price WHERE price_kind_id = %s AND product_id = %s AND price_date = %s",
                    (kind_id, product_id, on)).rowcount == 0:
        raise PriceError(f"Цены на {on:%d.%m.%Y} нет")


def price_list(conn, kind_id: int, on: date) -> list[dict]:
    """Действующие на дату цены вида цен: по товару — последняя цена не позже даты."""
    get_kind(conn, kind_id)
    return conn.execute(
        "SELECT DISTINCT ON (p.product_id) p.product_id, pr.code, pr.name AS product, p.price_date, p.price "
        "FROM product_price p JOIN catalog_product pr ON pr.id = p.product_id "
        "WHERE p.price_kind_id = %s AND p.price_date <= %s "
        "ORDER BY p.product_id, p.price_date DESC", (kind_id, on)).fetchall()


def price_history(conn, kind_id: int, product_id: int) -> list[dict]:
    return conn.execute(
        "SELECT price_date, price FROM product_price WHERE price_kind_id = %s AND product_id = %s "
        "ORDER BY price_date DESC", (kind_id, product_id)).fetchall()


def warehouse_kind(conn, warehouse_id: int) -> dict | None:
    """Вид цен склада, иначе вид цен по умолчанию."""
    return conn.execute(
        "SELECT k.* FROM catalog_price_kind k WHERE k.id = coalesce("
        "(SELECT price_kind_id FROM catalog_warehouse WHERE id = %s), "
        "(SELECT id FROM catalog_price_kind WHERE is_default))", (warehouse_id,)).fetchone()


def price_on(conn, kind_id: int, product_id: int, on: date) -> Decimal | None:
    row = conn.execute(
        "SELECT price FROM product_price WHERE price_kind_id = %s AND product_id = %s AND price_date <= %s "
        "ORDER BY price_date DESC LIMIT 1", (kind_id, product_id, on)).fetchone()
    return row["price"] if row else None


def sale_price(conn, warehouse_id: int, product_id: int, on: date,
               prices_include_vat: bool | None = None) -> dict | None:
    """Цена продажи товара со склада на дату: {price, includes_vat, price_kind_id, price_kind}.

    prices_include_vat — как цены указаны в документе; если не так, как в виде цен, цена
    пересчитывается по ставке НДС товара (или ставке по умолчанию). None — цены нет.
    """
    kind = warehouse_kind(conn, warehouse_id)
    if kind is None:
        return None
    price = price_on(conn, kind["id"], product_id, on)
    if price is None:
        return None
    includes_vat = kind["includes_vat"]
    if prices_include_vat is not None and prices_include_vat != includes_vat:
        row = conn.execute(
            "SELECT coalesce(r.percent, 0) AS percent FROM catalog_vat_rate r WHERE r.id = coalesce("
            "(SELECT vat_rate_id FROM catalog_product WHERE id = %s), "
            "(SELECT id FROM catalog_vat_rate WHERE is_default))", (product_id,)).fetchone()
        p = row["percent"] if row else Decimal(0)
        price = price * 100 / (100 + p) if includes_vat else price * (100 + p) / 100
        price = price.quantize(Decimal("0.0001"))
        includes_vat = prices_include_vat
    return {"price": price, "includes_vat": includes_vat, "price_kind_id": kind["id"],
            "price_kind": kind["name"]}


def set_warehouse_kind(conn, warehouse_id: int, kind_id: int | None) -> None:
    if kind_id is not None:
        kind = get_kind(conn, kind_id)
        if kind["deletion_mark"]:
            raise PriceError(f"Вид цен «{kind['name']}» помечен на удаление")
    if conn.execute("UPDATE catalog_warehouse SET price_kind_id = %s WHERE id = %s",
                    (kind_id, warehouse_id)).rowcount == 0:
        raise PriceError(f"Склад {warehouse_id} не найден")
