"""Метод «по цене продажи» (розница): наценка и НДС по складу, средний процент за месяц, переоценка."""
from datetime import date
from decimal import Decimal as D

import pytest

from core import catalogs, organizations, prices, register as reg, retail, vat
from core import counterparties as cps
from core import documents as docs
from core.documents import ISSUE, PURCHASE, RECEIPT, REVALUATION, SALE, Line
from core.errors import DocumentError
from core.organizations import OrganizationError
from tests.conftest import d


@pytest.fixture
def shop(conn, data):
    """Организация-розница, вид цен «Розничная» (с НДС): кофе 120, чай 60."""
    organizations.set_cost_method(conn, data["org"], "retail")
    kind = prices.create_kind(conn, "Розничная")
    prices.set_price(conn, kind, data["coffee"], date(2026, 12, 1), 120)
    prices.set_price(conn, kind, data["tea"], date(2026, 12, 1), 60)
    data["kind"] = kind
    return data


def receive(conn, data, day, qty, price, product="coffee"):
    return docs.create_document(conn, RECEIPT, None, d(day), data["main"], [Line(data[product], qty, price)],
                                post=True)


def issue(conn, data, day, qty, product="coffee", hour=12):
    return docs.create_document(conn, ISSUE, None, d(day, hour), data["main"], [Line(data[product], qty)],
                                post=True)


def line(conn, doc_id):
    ln = docs.get_document(conn, doc_id)["lines"][0]
    return ln["retail_value"], ln["retail_vat"], ln["retail_margin"], ln["cost"]


def set_seven_percent_tea(conn, data):
    seven = next(r["id"] for r in vat.list_rates(conn) if r["name"] == "7%")
    catalogs.set_product_vat_rate(conn, data["tea"], seven)


def test_receipt_at_sale_price(conn, shop):
    r = receive(conn, shop, 1, 10, 80)
    # 10 × 120 = 1200 в ценах продажи; НДС 1200 × 20/120 = 200; наценка 1200 − 200 − 800 = 200.
    assert line(conn, r) == (D("1200.00"), D("200.00"), D("200.00"), D("800.00"))
    i = issue(conn, shop, 2, 4)
    # Продажная 480, НДС 80, наценка (480 − 80) × 200 / 1000 = 80, себестоимость 320.
    assert line(conn, i) == (D("480.00"), D("80.00"), D("80.00"), D("320.00"))
    assert reg.balances(conn, warehouse_id=shop["main"])[0]["amount"] == D("720.00")  # в ценах продажи
    [row] = reg.retail_balances(conn)
    assert (row["retail"], row["vat"], row["margin"], row["cost"]) == (720, 120, 120, 480)


def test_margin_per_product(conn, shop):
    receive(conn, shop, 1, 10, 80)                    # кофе: наценка 200
    receive(conn, shop, 1, 10, 50, product="tea")     # чай: 600, НДС 100, наценка 0
    i = issue(conn, shop, 2, 5)
    # Процент по товару: наценка чая на кофе не влияет — себестоимость ровно закупочная.
    # (При общем проценте по складу было бы 433.33.)
    assert line(conn, i) == (D("600.00"), D("100.00"), D("100.00"), D("400.00"))
    assert [r["product_id"] for r in reg.retail_balances(conn)] == [shop["coffee"], shop["tea"]]


def test_margin_with_or_without_vat(conn, data):
    set_seven_percent_tea(conn, data)
    results = {}
    for includes_vat in (False, True):
        org = organizations.create_organization(conn, f"Clara Dubois Retail {int(includes_vat)}")
        organizations.set_cost_method(conn, org, "retail")
        organizations.set_margin_includes_vat(conn, org, includes_vat)
        if not includes_vat:
            kind = prices.create_kind(conn, "Розничная")
            prices.set_price(conn, kind, data["coffee"], date(2026, 12, 1), 120)
            prices.set_price(conn, kind, data["tea"], date(2026, 12, 1), 60)
        for product, cost in (("coffee", 80), ("tea", 50)):
            docs.create_document(conn, RECEIPT, None, d(1), data["main"], [Line(data[product], 10, cost)],
                                 post=True, organization_id=org)
        i = docs.create_document(conn, ISSUE, None, d(2), data["main"], [Line(data["coffee"], 5)], post=True,
                                 organization_id=org)
        results[includes_vat] = line(conn, i)
    # Процент по каждому товару с одной ставкой НДС: оба варианта дают одну себестоимость.
    assert results[False] == results[True] == (D("600.00"), D("100.00"), D("100.00"), D("400.00"))


def test_sold_out_takes_all_margin(conn, shop):
    receive(conn, shop, 1, 3, "33.33")
    receive(conn, shop, 1, 7, "51.17", product="tea")
    a = issue(conn, shop, 2, 1)
    b = issue(conn, shop, 3, 2)
    c = issue(conn, shop, 3, 7, product="tea", hour=13)
    assert sum(line(conn, x)[3] for x in (a, b, c)) == D("99.99") + D("358.19")
    assert reg.retail_balances(conn) == []


def test_backdated_receipt_changes_margin_of_month(conn, shop):
    receive(conn, shop, 1, 10, 80)
    i = issue(conn, shop, 3, 5)
    assert line(conn, i)[3] == D("400.00")
    t = receive(conn, shop, 2, 10, 100)                     # задним числом, тот же месяц: наценка 0
    # Месяц: продажная 2400, НДС 400, наценка 200 → процент 200 / 2000; наценка расхода 500 × 0.1 = 50.
    assert line(conn, i)[3] == D("450.00")
    docs.unpost(conn, t)
    assert line(conn, i)[3] == D("400.00")


def test_next_month_uses_closing_balance(conn, shop):
    receive(conn, shop, 1, 10, 80)
    receive(conn, shop, 1, 10, 50, product="tea")
    issue(conn, shop, 2, 4)                                 # кофе на конец года: 720, НДС 120, наценка 120
    i = docs.create_document(conn, ISSUE, None, date_(2027, 1, 5), shop["main"], [Line(shop["coffee"], 3)],
                             post=True)
    # Январь: процент 120 / 600 от остатка на начало; 3 шт: 360, НДС 60, наценка 300 × 0.2 = 60.
    assert line(conn, i) == (D("360.00"), D("60.00"), D("60.00"), D("240.00"))


def date_(y, m, dd):
    from datetime import datetime
    return datetime(y, m, dd, 12)


def test_revaluation_fill_and_post(conn, shop):
    receive(conn, shop, 1, 10, 80)
    prices.set_price(conn, shop["kind"], shop["coffee"], date(2026, 12, 5), 150)
    lines = retail.revaluation_lines(conn, shop["org"], shop["main"], date(2026, 12, 5))
    assert [(r["quantity"], r["old_price"], r["price"]) for r in lines] == [(10, 120, 150)]
    rv = docs.create_document(conn, REVALUATION, None, d(5), shop["main"],
                              [Line(r["product_id"], r["quantity"], r["price"], old_price=r["old_price"])
                               for r in lines], post=True)
    assert docs.get_document(conn, rv)["amount"] == D("300.00")
    assert line(conn, rv)[:3] == (D("300.00"), D("50.00"), D("250.00"))
    assert retail.revaluation_lines(conn, shop["org"], shop["main"], date(2026, 12, 5)) == lines  # цены те же
    i = issue(conn, shop, 6, 10)
    assert line(conn, i) == (D("1500.00"), D("250.00"), D("450.00"), D("800.00"))


def test_markdown_within_margin(conn, shop):
    receive(conn, shop, 1, 10, 80)
    rv = docs.create_document(conn, REVALUATION, None, d(5), shop["main"],
                              [Line(shop["coffee"], 10, 108, old_price=120)], post=True)
    assert docs.get_document(conn, rv)["lines"][0]["loss"] == 0      # 108 без НДС = 90 > себестоимости 80
    [row] = reg.retail_balances(conn)
    assert (row["retail"], row["vat"], row["margin"], row["cost"]) == (1080, 180, 100, 800)


def test_markdown_below_cost_is_impairment(conn, shop):
    receive(conn, shop, 1, 10, 80)
    rv = docs.create_document(conn, REVALUATION, None, d(5), shop["main"],
                              [Line(shop["coffee"], 10, 90, old_price=120)], post=True)
    # Новая цена без НДС 75 ниже себестоимости 80: потеря 10 × 5 = 50; наценка уходит в ноль, не в минус.
    assert docs.get_document(conn, rv)["lines"][0]["loss"] == D("50.00")
    [row] = reg.retail_balances(conn)
    assert (row["retail"], row["vat"], row["margin"], row["cost"]) == (900, 150, 0, 750)
    # Вторая уценка: старая цена уже ниже себестоимости — потеря вся уценка без НДС.
    rv2 = docs.create_document(conn, REVALUATION, None, d(6), shop["main"],
                               [Line(shop["coffee"], 10, 60, old_price=90)], post=True)
    assert docs.get_document(conn, rv2)["lines"][0]["loss"] == D("250.00")
    i = issue(conn, shop, 7, 10)
    assert line(conn, i) == (D("600.00"), D("100.00"), D("0.00"), D("500.00"))


def test_revaluation_rules(conn, shop):
    with pytest.raises(DocumentError, match="старую и новую"):
        docs.create_document(conn, REVALUATION, None, d(5), shop["main"], [Line(shop["coffee"], 10, 90)])
    with pytest.raises(DocumentError, match="равна старой"):
        docs.create_document(conn, REVALUATION, None, d(5), shop["main"],
                             [Line(shop["coffee"], 10, 90, old_price=90)])
    with pytest.raises(DocumentError, match="старая цена не указывается"):
        docs.create_document(conn, RECEIPT, None, d(5), shop["main"], [Line(shop["coffee"], 10, 90, old_price=1)])
    other = organizations.create_organization(conn, "Daniel Keller Wholesale")
    with pytest.raises(DocumentError, match="только организациям"):
        docs.create_document(conn, REVALUATION, None, d(5), shop["main"],
                             [Line(shop["coffee"], 10, 90, old_price=120)], organization_id=other)
    with pytest.raises(DocumentError, match="только организациям"):
        retail.revaluation_lines(conn, other, shop["main"], date(2026, 12, 5))
    num = docs.get_document(conn, docs.create_document(
        conn, REVALUATION, None, d(5), shop["main"], [Line(shop["coffee"], 1, 90, old_price=120)],
        organization_id=shop["org"]))["number"]
    assert num == "КЛ-ПЦ-000001"


def test_receipt_needs_sale_price(conn, shop):
    with pytest.raises(DocumentError, match="Нет цены продажи"):
        docs.create_document(
            conn, RECEIPT, None, d(1), shop["main"],
            [Line(catalogs.create_product(conn, "P-009", "Cocoa 250 g"), 1, 10)], post=True)


def test_policy_locked_after_posting(conn, shop):
    receive(conn, shop, 1, 1, 80)
    with pytest.raises(OrganizationError, match="НДС в наценке"):
        organizations.set_margin_includes_vat(conn, shop["org"], True)
    with pytest.raises(OrganizationError, match="метод себестоимости"):
        organizations.set_cost_method(conn, shop["org"], "average")


def test_sale_gross_profit_and_purchase(conn, shop):
    sup = cps.create_counterparty(conn, "Dubois Supplies", "14360570")
    buyer = cps.create_counterparty(conn, "Keller Kaffee GmbH", "DE811234567", country="DE")
    p = docs.create_document(conn, PURCHASE, None, d(1), shop["main"], [Line(shop["coffee"], 10, 96)],
                             post=True, counterparty_id=sup, prices_include_vat=True)
    assert line(conn, p) == (D("1200.00"), D("200.00"), D("200.00"), D("800.00"))
    s = docs.create_document(conn, SALE, None, d(2), shop["main"], [Line(shop["coffee"], 2, 120)],
                             post=True, counterparty_id=buyer, prices_include_vat=True)
    ln = docs.get_document(conn, s)["lines"][0]
    assert (ln["net_amount"], ln["cost"]) == (D("200.00"), D("160.00"))
