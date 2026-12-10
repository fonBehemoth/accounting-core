"""Средневзвешенная себестоимость: по каждой операции, по организации + складу + товару."""
from datetime import date
from decimal import Decimal as D

import pytest

from core import currencies, organizations
from core import counterparties as cps
from core import documents as docs
from core import register as reg
from core.documents import ISSUE, PURCHASE, RECEIPT, SALE, Line
from tests.conftest import d, day


def receipt(conn, data, dd, qty, price, wh="main", product="coffee", hour=12):
    return docs.create_document(conn, RECEIPT, None, d(dd, hour), data[wh], [Line(data[product], qty, price)],
                                post=True)


def issue(conn, data, dd, qty, wh="main", product="coffee", hour=12):
    return docs.create_document(conn, ISSUE, None, d(dd, hour), data[wh], [Line(data[product], qty)], post=True)


def cost(conn, doc_id):
    return [r["amount"] for r in conn.execute(
        "SELECT amount FROM reg_stock_movement WHERE recorder_id = %s ORDER BY line_no", (doc_id,)).fetchall()]


def value(conn, data, on=None, wh="main", product="coffee"):
    rows = reg.balances(conn, on, warehouse_id=data[wh], product_id=data[product])
    return sum((r["amount"] for r in rows), D(0))


def test_average_cost_per_operation(conn, data):
    receipt(conn, data, 1, 10, 100)    # 10 × 100 = 1000
    receipt(conn, data, 2, 10, 130)    # 20 шт на 2300, средняя 115
    i1 = issue(conn, data, 3, 4)       # 460
    assert cost(conn, i1) == [D("460.00")]
    receipt(conn, data, 4, 4, 160)     # 16 шт на 1840 + 640 = 20 шт на 2480, средняя 124
    i2 = issue(conn, data, 5, 6)       # 744
    assert cost(conn, i2) == [D("744.00")]
    assert value(conn, data) == D("1736.00")


def test_last_issue_takes_whole_value(conn, data):
    receipt(conn, data, 1, 3, 10)      # 30.00 за 3 шт
    a = issue(conn, data, 2, 1)        # 10.00
    receipt(conn, data, 2, 1, "0.01", hour=13)
    b = issue(conn, data, 3, 3)        # весь остаток
    assert value(conn, data) == 0 and sum(cost(conn, a) + cost(conn, b)) == D("30.01")


def test_backdated_receipt_recalculates_later_issues(conn, data):
    receipt(conn, data, 1, 10, 100)
    i1 = issue(conn, data, 5, 5)
    assert cost(conn, i1) == [D("500.00")]
    r = receipt(conn, data, 3, 10, 200)   # задним числом: средняя на 5-е = 150
    assert cost(conn, i1) == [D("750.00")]
    docs.unpost(conn, r)
    assert cost(conn, i1) == [D("500.00")]
    docs.post(conn, r)
    docs.update_document(conn, r, lines=[Line(data["coffee"], 10, 400)])  # 5000 / 20 = 250
    assert cost(conn, i1) == [D("1250.00")]
    assert value(conn, data) == D("3750.00")


def test_reorder_in_day_changes_cost(conn, data):
    receipt(conn, data, 1, 10, 100)
    i = issue(conn, data, 2, 5, hour=9)
    r = receipt(conn, data, 2, 10, 400, hour=10)   # после расхода в дне
    assert cost(conn, i) == [D("500.00")]
    docs.move_in_day(conn, r, 1)                   # приход раньше расхода: средняя 250
    assert cost(conn, i) == [D("1250.00")]


def test_cost_per_warehouse_and_organization(conn, data):
    receipt(conn, data, 1, 10, 100, wh="main")
    receipt(conn, data, 1, 10, 300, wh="branch")
    other = organizations.create_organization(conn, "Dubois Trade LLC")
    docs.create_document(conn, RECEIPT, None, d(1), data["main"], [Line(data["coffee"], 10, 500)],
                         post=True, organization_id=other)
    i = docs.create_document(conn, ISSUE, None, d(2), data["main"], [Line(data["coffee"], 1)],
                             post=True, organization_id=data["org"])
    assert cost(conn, i) == [D("100.00")]   # не смешивается ни со складом, ни с другой организацией


def test_purchase_cost_without_vat_and_in_base_currency(conn, data):
    sup = cps.create_counterparty(conn, "Dubois Supplies", "14360570")
    eur = currencies.create_currency(conn, "EUR")
    currencies.set_rate(conn, eur, date(2026, 12, 1), "48.50")
    docs.create_document(conn, PURCHASE, None, d(1), data["main"], [Line(data["coffee"], 10, 12)],
                         post=True, counterparty_id=sup)                 # 120 + НДС 24: стоимость 120
    docs.create_document(conn, PURCHASE, None, d(1), data["main"], [Line(data["tea"], 2, 10)],
                         post=True, counterparty_id=sup, currency_id=eur)  # 20 EUR = 970 грн + НДС
    assert value(conn, data) == D("120.00")
    assert value(conn, data, product="tea") == D("970.00")
    sale = docs.create_document(conn, SALE, None, d(2), data["main"], [Line(data["coffee"], 5, 50)],
                                post=True, counterparty_id=sup)
    assert cost(conn, sale) == [D("60.00")]


def test_non_payer_includes_vat_in_cost(conn, data):
    organizations.set_vat_payer(conn, data["org"], False)
    sup = cps.create_counterparty(conn, "Dubois Supplies", "14360570")
    docs.create_document(conn, PURCHASE, None, d(1), data["main"], [Line(data["coffee"], 10, 12)],
                         post=True, counterparty_id=sup)
    assert value(conn, data) == D("144.00")


def test_turnovers_with_amounts(conn, data):
    receipt(conn, data, 1, 10, 100)
    issue(conn, data, 10, 4)
    [row] = reg.turnovers(conn, day(5), day(31))
    assert (row["opening_amount"], row["expense_amount"], row["closing_amount"]) == (1000, 400, 600)


def test_totals_amounts_match_movements_after_recalculation(conn, data):
    receipt(conn, data, 1, 8, 13)
    for n in range(2, 10):
        issue(conn, data, n, 1)
    receipt(conn, data, 1, 5, 29, hour=13)     # пересчёт всех расходов
    totals = conn.execute("SELECT sum(receipt_amount) AS r, sum(expense_amount) AS e FROM reg_stock_totals").fetchone()
    moves = conn.execute("SELECT sum(amount) FILTER (WHERE movement = 'receipt') AS r, "
                         "sum(amount) FILTER (WHERE movement = 'expense') AS e FROM reg_stock_movement").fetchone()
    assert (totals["r"], totals["e"]) == (moves["r"], moves["e"])
    assert value(conn, data) == totals["r"] - totals["e"]


# --- ФИФО -----------------------------------------------------------------------------------

@pytest.fixture
def fifo(conn, data):
    organizations.set_cost_method(conn, data["org"], "fifo")


def test_fifo_takes_earliest_batches(conn, data, fifo):
    receipt(conn, data, 1, 10, 100)
    receipt(conn, data, 2, 10, 130)
    i1 = issue(conn, data, 3, 4)          # из первой партии: 400
    i2 = issue(conn, data, 4, 8)          # 6 × 100 + 2 × 130 = 860
    assert (cost(conn, i1), cost(conn, i2)) == ([D("400.00")], [D("860.00")])
    assert value(conn, data) == D("1040.00")   # 8 × 130


def test_fifo_backdated_receipt_changes_batches(conn, data, fifo):
    receipt(conn, data, 1, 5, 100)
    receipt(conn, data, 5, 5, 300)
    i = issue(conn, data, 10, 7)          # 5 × 100 + 2 × 300 = 1100
    assert cost(conn, i) == [D("1100.00")]
    receipt(conn, data, 3, 5, 200)        # задним числом между партиями: 5 × 100 + 2 × 200 = 900
    assert cost(conn, i) == [D("900.00")]


def test_fifo_recalc_starts_from_partially_used_batch(conn, data, fifo):
    receipt(conn, data, 1, 3, 10)         # 30.00
    issue(conn, data, 2, 1)               # 10.00, в партии осталось 2 на 20.00
    receipt(conn, data, 3, 3, 20)         # 60.00
    i = issue(conn, data, 10, 3)          # 2 × 10 + 1 × 20 = 40
    assert cost(conn, i) == [D("40.00")]
    # Изменение после 2-го числа: пересчёт начинается с остатка партий на 5-е.
    j = issue(conn, data, 5, 1)           # из остатка первой партии (2 шт. на 20.00): 10
    assert cost(conn, j) == [D("10.00")]
    assert cost(conn, i) == [D("50.00")]  # теперь 1 × 10 + 2 × 20


def test_fifo_rounding_has_no_tail(conn, data, fifo):
    receipt(conn, data, 1, 3, "3.33")     # 9.99
    a = issue(conn, data, 2, 1)
    b = issue(conn, data, 3, 1)
    c = issue(conn, data, 4, 1)
    assert sum(cost(conn, a) + cost(conn, b) + cost(conn, c)) == D("9.99") and value(conn, data) == 0


def test_cost_method_cannot_change_after_posting(conn, data):
    receipt(conn, data, 1, 1, 10)
    with pytest.raises(organizations.OrganizationError, match="метод себестоимости изменить нельзя"):
        organizations.set_cost_method(conn, data["org"], "fifo")
    with pytest.raises(organizations.OrganizationError, match="Неизвестный"):
        organizations.set_cost_method(conn, data["org"], "lifo")
