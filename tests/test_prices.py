from datetime import date
from decimal import Decimal as D

import pytest

from core import catalogs, deletion, prices, vat
from core.prices import PriceError


def test_kinds_and_default(conn):
    retail = prices.create_kind(conn, "Розничная")
    wholesale = prices.create_kind(conn, "Оптовая", includes_vat=False)
    assert prices.get_kind(conn, retail)["is_default"] is True       # первый вид — по умолчанию
    assert prices.get_kind(conn, wholesale)["is_default"] is False
    with pytest.raises(PriceError, match="уже есть"):
        prices.create_kind(conn, "Оптовая")
    prices.set_default_kind(conn, wholesale)
    assert [k["name"] for k in prices.list_kinds(conn)] == ["Оптовая", "Розничная"]
    with pytest.raises(deletion.DeletionError, match="по умолчанию"):
        deletion.set_mark(conn, "price_kind", wholesale, True)


def test_price_acts_until_next_date(conn, data):
    retail = prices.create_kind(conn, "Розничная")
    prices.set_price(conn, retail, data["coffee"], date(2026, 12, 1), 540)
    prices.set_price(conn, retail, data["coffee"], date(2026, 12, 10), 560)
    prices.set_price(conn, retail, data["tea"], date(2026, 12, 5), "149.80")
    assert prices.price_on(conn, retail, data["coffee"], date(2026, 12, 9)) == 540
    assert prices.price_on(conn, retail, data["coffee"], date(2026, 11, 30)) is None
    rows = prices.price_list(conn, retail, date(2026, 12, 31))
    assert [(r["product"], r["price"]) for r in rows] == [("Coffee beans 1 kg", 560), ("Green tea 100 g", D("149.80"))]
    prices.delete_price(conn, retail, data["coffee"], date(2026, 12, 10))
    assert prices.price_on(conn, retail, data["coffee"], date(2026, 12, 31)) == 540


def test_sale_price_by_warehouse_kind(conn, data):
    retail = prices.create_kind(conn, "Розничная")              # по умолчанию, с НДС
    shop = prices.create_kind(conn, "Магазин на Подоле")
    prices.set_price(conn, retail, data["coffee"], date(2026, 12, 1), 540)
    prices.set_price(conn, shop, data["coffee"], date(2026, 12, 1), 600)
    prices.set_warehouse_kind(conn, data["branch"], shop)
    assert prices.sale_price(conn, data["main"], data["coffee"], date(2026, 12, 2))["price"] == 540
    assert prices.sale_price(conn, data["branch"], data["coffee"], date(2026, 12, 2))["price"] == 600
    # В документе цены без НДС — цена пересчитывается по ставке товара (20%).
    assert prices.sale_price(conn, data["main"], data["coffee"], date(2026, 12, 2), False)["price"] == 450
    seven = next(r["id"] for r in vat.list_rates(conn) if r["name"] == "7%")
    catalogs.set_product_vat_rate(conn, data["coffee"], seven)
    assert prices.sale_price(conn, data["main"], data["coffee"], date(2026, 12, 2), False)["price"] == D("504.6729")
    assert prices.sale_price(conn, data["main"], data["tea"], date(2026, 12, 2)) is None


def test_kind_used_by_warehouse_is_kept_on_delete(conn, data):
    retail = prices.create_kind(conn, "Розничная")
    shop = prices.create_kind(conn, "Магазин")
    prices.set_warehouse_kind(conn, data["branch"], shop)
    deletion.set_mark(conn, "price_kind", shop, True)
    [kept] = deletion.delete_marked(conn)["kept"]
    assert kept["reason"] == "указан у складов: Branch warehouse (Dubois Trade)"
    with pytest.raises(PriceError, match="помечен"):
        prices.set_price(conn, shop, data["coffee"], date(2026, 12, 1), 1)
