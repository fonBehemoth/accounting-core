"""Цены, суммы, НДС, валюта документа."""
from datetime import date
from decimal import Decimal as D

import pytest

from core import catalogs, currencies, deletion, organizations, vat
from core import counterparties as cps
from core import documents as docs
from core.documents import ISSUE, PURCHASE, RECEIPT, SALE, Line
from core.errors import DocumentError
from core.pricing import LineIn, calculate, distribute
from tests.conftest import d


def rate_id(conn, name):
    return next(r["id"] for r in vat.list_rates(conn) if r["name"] == name)


@pytest.fixture
def sup(conn):
    return cps.create_counterparty(conn, "Dubois Supplies", "14360570")


def purchase(conn, data, sup, lines, **kw):
    return docs.create_document(conn, PURCHASE, None, d(kw.pop("day", 1)), data["main"], lines,
                                counterparty_id=sup, **kw)


# --- Расчёт без базы ------------------------------------------------------------------------

def test_distribute_keeps_total():
    assert distribute(D("0.20"), [D("0.33")] * 3, 2) == [D("0.07"), D("0.07"), D("0.06")]
    assert distribute(D("10.00"), [D(1), D(1), D(1)], 2) == [D("3.34"), D("3.33"), D("3.33")]
    assert sum(distribute(D("7.77"), [D("1.11"), D("2.22"), D("5.55")], 2)) == D("7.77")


def test_vat_rounded_once_per_document():
    # По строкам было бы 0.07 × 3 = 0.21; от итога 0.99 × 20% = 0.198 -> 0.20.
    out = calculate([LineIn(D(1), D("0.33"), D(20), 1)] * 3, False, 2)
    assert [o.vat_amount for o in out] == [D("0.07"), D("0.07"), D("0.06")]
    assert sum(o.vat_amount for o in out) == D("0.20")


def test_vat_included_in_price_and_mixed_rates():
    out = calculate([LineIn(D(1), D(120), D(20), "20"), LineIn(D(2), D("53.50"), D(7), "7"),
                     LineIn(D(1), D(50), None, None)], True, 2)
    assert [(o.amount, o.vat_amount, o.net_amount) for o in out] == [
        (D("120.00"), D("20.00"), D("100.00")), (D("107.00"), D("7.00"), D("100.00")),
        (D("50.00"), D("0.00"), D("50.00"))]


def test_base_currency_amounts():
    out = calculate([LineIn(D(1), D(100), D(20), 1)], False, 2, rate=D("48.125"))
    assert (out[0].net_base, out[0].vat_base) == (D("4812.50"), D("962.50"))


# --- Документы ------------------------------------------------------------------------------

def test_purchase_sums_and_default_rates(conn, data, sup):
    vat_payer_rate = rate_id(conn, "7%")
    catalogs.set_product_vat_rate(conn, data["tea"], vat_payer_rate)
    doc_id = purchase(conn, data, sup, [Line(data["coffee"], 2, "10.50"), Line(data["tea"], 1, 100)])
    doc = docs.get_document(conn, doc_id)
    assert doc["prices_include_vat"] is False
    assert [(ln["amount"], ln["vat_amount"], ln["net_base"]) for ln in doc["lines"]] == [
        (D("21.00"), D("4.20"), D("21.00")), (D("100.00"), D("7.00"), D("100.00"))]
    assert (doc["amount"], doc["vat_amount"]) == (D("132.20"), D("11.20"))
    assert doc["lines"][0]["vat_rate_id"] == rate_id(conn, "20%")  # ставка по умолчанию


def test_prices_include_vat_default_from_counterparty(conn, data, sup):
    cps.set_prices_include_vat(conn, sup, True)
    doc = docs.get_document(conn, purchase(conn, data, sup, [Line(data["coffee"], 1, 120)]))
    assert doc["prices_include_vat"] is True and (doc["amount"], doc["vat_amount"]) == (D(120), D(20))
    docs.update_document(conn, doc["id"], prices_include_vat=False)
    assert docs.get_document(conn, doc["id"])["amount"] == D(144)


def test_price_rules_by_document_type(conn, data, sup):
    with pytest.raises(DocumentError, match="укажите цену"):
        purchase(conn, data, sup, [Line(data["coffee"], 1)])
    with pytest.raises(DocumentError, match="цена не указывается"):
        docs.create_document(conn, ISSUE, None, d(1), data["main"], [Line(data["coffee"], 1, 5)])
    with pytest.raises(DocumentError, match="НДС не указывается"):
        docs.create_document(conn, RECEIPT, None, d(1), data["main"],
                             [Line(data["coffee"], 1, 5, rate_id(conn, "20%"))])
    eur = currencies.create_currency(conn, "EUR")
    currencies.set_rate(conn, eur, date(2026, 12, 1), 48)
    with pytest.raises(DocumentError, match="только в основной валюте"):
        docs.create_document(conn, RECEIPT, None, d(1), data["main"], [Line(data["coffee"], 1, 5)],
                             currency_id=eur)
    receipt = docs.create_document(conn, RECEIPT, None, d(1), data["main"], [Line(data["coffee"], 3, 5)])
    assert docs.get_document(conn, receipt)["amount"] == D(15)
    issue = docs.create_document(conn, ISSUE, None, d(2), data["main"], [Line(data["coffee"], 1)])
    assert docs.get_document(conn, issue)["amount"] is None


def test_currency_document_uses_rate_on_its_date(conn, data, sup):
    eur = currencies.create_currency(conn, "EUR")
    with pytest.raises(currencies.CurrencyError, match="Нет курса EUR на 01.12.2026"):
        purchase(conn, data, sup, [Line(data["coffee"], 1, 100)], currency_id=eur)
    currencies.set_rate(conn, eur, date(2026, 12, 1), "48.10")
    currencies.set_rate(conn, eur, date(2026, 12, 5), "48.50")
    doc_id = purchase(conn, data, sup, [Line(data["coffee"], 1, 100)], currency_id=eur, day=3)
    doc = docs.get_document(conn, doc_id)
    assert doc["currency_rate"] == D("48.10") and doc["lines"][0]["net_base"] == D("4810.00")
    docs.update_document(conn, doc_id, doc_date=d(6))
    doc = docs.get_document(conn, doc_id)
    assert doc["currency_rate"] == D("48.50") and doc["lines"][0]["net_base"] == D("4850.00")


def test_sale_by_non_payer_is_without_vat(conn, data, sup):
    organizations.set_vat_payer(conn, data["org"], False)
    sale = docs.create_document(conn, SALE, None, d(1), data["main"], [Line(data["coffee"], 1, 50)],
                                counterparty_id=sup)
    doc = docs.get_document(conn, sale)
    assert doc["lines"][0]["vat_rate_id"] == rate_id(conn, "Без НДС") and doc["vat_amount"] == 0
    with pytest.raises(DocumentError, match="не плательщик НДС"):
        docs.update_document(conn, sale, lines=[Line(data["coffee"], 1, 50, rate_id(conn, "20%"))])
    organizations.set_vat_payer(conn, data["org"], True)
    with pytest.raises(DocumentError, match="плательщик НДС — ставка «Без НДС» не подходит"):
        docs.update_document(conn, sale, lines=[Line(data["coffee"], 1, 50, rate_id(conn, "Без НДС"))])


def test_vat_rate_validity_and_marks(conn, data, sup):
    old = vat.create_rate(conn, "Old 10%", "rate", 10, active_to=date(2026, 11, 30))
    with pytest.raises(DocumentError, match="не действует на 01.12.2026"):
        purchase(conn, data, sup, [Line(data["coffee"], 1, 10, old)])
    r7 = rate_id(conn, "7%")
    doc = purchase(conn, data, sup, [Line(data["coffee"], 1, 10, r7)])
    deletion.set_mark(conn, "vat_rate", r7, True)
    docs.update_document(conn, doc, lines=[Line(data["coffee"], 2, 10, r7)])  # уже выбранная — можно
    with pytest.raises(DocumentError, match="помечена на удаление"):
        purchase(conn, data, sup, [Line(data["coffee"], 1, 10, r7)])
    with pytest.raises(deletion.DeletionError, match="по умолчанию"):
        deletion.set_mark(conn, "vat_rate", rate_id(conn, "20%"), True)


def test_vat_rate_catalog_rules(conn, data):
    with pytest.raises(vat.VatError, match="процент"):
        vat.create_rate(conn, "X", "rate")
    with pytest.raises(vat.VatError, match="процента нет"):
        vat.create_rate(conn, "X", "exempt", 5)
    r = vat.create_rate(conn, "21%", "rate", 21, active_from=date(2027, 1, 1))
    vat.set_default(conn, r)
    assert vat.default_rate(conn)["name"] == "21%"
    catalogs.set_product_vat_rate(conn, data["tea"], rate_id(conn, "14%"))
    deletion.set_mark(conn, "vat_rate", rate_id(conn, "14%"), True)
    [kept] = deletion.delete_marked(conn)["kept"]
    assert kept["reason"] == "указана в товарах: Green tea 100 g"


def test_preview_does_not_save_or_take_number(conn, data, sup):
    doc = docs.preview(conn, PURCHASE, d(1), data["main"], [Line(data["coffee"], 3, 10)], counterparty_id=sup)
    assert doc["id"] is None and doc["amount"] == D(36)
    assert docs.list_documents(conn, date(2026, 12, 1), date(2026, 12, 31)) == []
    real = purchase(conn, data, sup, [Line(data["coffee"], 1, 10)])
    assert docs.get_document(conn, real)["number"] == "КЛ-ПН-2026-000001"
