import threading
from datetime import date, datetime
from decimal import Decimal

import pytest

from core import documents as docs
from core import organizations
from core import register as reg
from core.documents import ISSUE, RECEIPT, Line
from core.errors import DocumentError, NegativeBalanceError
from tests.conftest import d, day


def movements(conn, doc_id):
    return conn.execute(
        "SELECT movement, period, warehouse_id, product_id, quantity "
        "FROM reg_stock_movement WHERE recorder_id = %s ORDER BY line_no",
        (doc_id,),
    ).fetchall()


def receipt(conn, data, number, dd, qty, product="coffee", wh="main", post=True, hour=12):
    return docs.create_document(conn, RECEIPT, number, d(dd, hour), data[wh],
                                [Line(data[product], qty, 10)], post=post)


def issue(conn, data, number, dd, qty, product="coffee", wh="main", post=True, hour=12):
    return docs.create_document(conn, ISSUE, number, d(dd, hour), data[wh],
                                [Line(data[product], qty)], post=post)


def bal(conn, data, on=None, boundary=reg.END_OF_DAY, product="coffee", wh="main"):
    return reg.balance(conn, data[wh], data[product], on, boundary)


# --- Проведение ---------------------------------------------------------------

def test_draft_has_no_movements(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10, post=False)
    assert movements(conn, doc) == []
    assert docs.get_document(conn, doc)["posted"] is False
    assert bal(conn, data) == 0


def test_receipt_posting_creates_receipt_movements(conn, data):
    doc = docs.create_document(conn, RECEIPT, "R-1", d(1), data["main"],
                               [Line(data["coffee"], 10, 10), Line(data["tea"], "2.5", 10)], post=True)
    assert movements(conn, doc) == [
        {"movement": "receipt", "period": day(1), "warehouse_id": data["main"],
         "product_id": data["coffee"], "quantity": Decimal("10")},
        {"movement": "receipt", "period": day(1), "warehouse_id": data["main"],
         "product_id": data["tea"], "quantity": Decimal("2.5")},
    ]
    assert docs.get_document(conn, doc)["posted"] is True
    assert bal(conn, data) == 10
    assert bal(conn, data, product="tea") == Decimal("2.5")


def test_issue_posting_reduces_balance(conn, data):
    receipt(conn, data, "R-1", 1, 10)
    doc = issue(conn, data, "I-1", 2, 4)
    assert movements(conn, doc)[0]["movement"] == "expense"
    assert bal(conn, data) == 6


def test_issue_exactly_to_zero_is_allowed(conn, data):
    receipt(conn, data, "R-1", 1, 10)
    issue(conn, data, "I-1", 2, 10)
    assert bal(conn, data) == 0


def test_balances_are_separate_per_warehouse(conn, data):
    receipt(conn, data, "R-1", 1, 10, wh="main")
    with pytest.raises(NegativeBalanceError):
        issue(conn, data, "I-1", 2, 1, wh="branch")


# --- Порядок документов в дне ---------------------------------------------------

def test_new_documents_go_to_end_of_day(conn, data):
    receipt(conn, data, "R-1", 5, 10, hour=18)
    issue(conn, data, "I-1", 5, 1, hour=9)       # время раньше, но документ новее
    receipt(conn, data, "R-2", 6, 1)
    assert [(r["number"], r["day_order"]) for r in docs.list_day(conn, day(5))] == [
        ("R-1", 1), ("I-1", 2)]
    assert docs.list_day(conn, day(6))[0]["day_order"] == 1


def test_time_does_not_define_order(conn, data):
    """Расход в 09:00 после прихода в 18:00 того же дня проходит: важен номер в дне."""
    receipt(conn, data, "R-1", 5, 10, hour=18)
    issue(conn, data, "I-1", 5, 10, hour=9)
    assert bal(conn, data) == 0


def test_issue_created_before_receipt_same_day_fails_until_moved(conn, data):
    i = issue(conn, data, "I-1", 5, 3, post=False)  # № 1 в дне
    receipt(conn, data, "R-1", 5, 3)                # № 2 в дне
    with pytest.raises(NegativeBalanceError):
        docs.post(conn, i)
    docs.move_in_day(conn, i, 2)                    # расход после прихода
    docs.post(conn, i)
    assert bal(conn, data) == 0


def test_move_in_day_renumbers_others(conn, data):
    a = receipt(conn, data, "R-1", 5, 1)
    b = receipt(conn, data, "R-2", 5, 1)
    c = receipt(conn, data, "R-3", 5, 1)
    docs.move_in_day(conn, c, 1)
    assert [r["id"] for r in docs.list_day(conn, day(5))] == [c, a, b]
    assert [r["day_order"] for r in docs.list_day(conn, day(5))] == [1, 2, 3]


def test_move_in_day_that_breaks_balance_is_rejected(conn, data):
    r = receipt(conn, data, "R-1", 5, 10)
    issue(conn, data, "I-1", 5, 10)
    with pytest.raises(NegativeBalanceError) as e:
        docs.move_in_day(conn, r, 2)  # приход после расхода — расход уйдёт в минус
    assert e.value.shortages[0]["number"] == "I-1"
    assert [x["number"] for x in docs.list_day(conn, day(5))] == ["R-1", "I-1"]


def test_move_in_day_out_of_range(conn, data):
    r = receipt(conn, data, "R-1", 5, 10)
    with pytest.raises(DocumentError):
        docs.move_in_day(conn, r, 2)


def test_moving_document_to_other_day_goes_to_end_and_compacts_old_day(conn, data):
    a = receipt(conn, data, "R-1", 5, 1)
    b = receipt(conn, data, "R-2", 5, 1)
    c = receipt(conn, data, "R-3", 5, 1)
    receipt(conn, data, "R-4", 6, 1)
    docs.update_document(conn, a, doc_date=d(6))
    assert [(r["id"], r["day_order"]) for r in docs.list_day(conn, day(5))] == [(b, 1), (c, 2)]
    assert [r["number"] for r in docs.list_day(conn, day(6))] == ["R-4", "R-1"]
    assert docs.get_document(conn, a)["day_order"] == 2


# --- Остаток на начало и конец дня --------------------------------------------------

def test_balance_start_and_end_of_day(conn, data):
    receipt(conn, data, "R-1", 1, 10)
    issue(conn, data, "I-1", 5, 3)
    receipt(conn, data, "R-2", 9, 7)
    assert bal(conn, data, date(2026, 11, 30)) == 0
    assert bal(conn, data, day(1), reg.START_OF_DAY) == 0
    assert bal(conn, data, day(1)) == 10                      # по умолчанию конец дня
    assert bal(conn, data, day(1), reg.END_OF_DAY) == 10
    assert bal(conn, data, day(5), reg.START_OF_DAY) == 10
    assert bal(conn, data, day(5), reg.END_OF_DAY) == 7
    assert bal(conn, data, day(31)) == 14
    assert bal(conn, data) == 14


def test_balance_across_months_uses_totals_correctly(conn, data):
    for n, (dt, qty) in enumerate([(date(2026, 1, 15), 5), (date(2026, 2, 1), 7),
                                   (date(2026, 2, 28), 11), (date(2026, 3, 31), 13)]):
        docs.create_document(conn, RECEIPT, f"R-{n}", datetime.combine(dt, datetime.min.time()),
                             data["main"], [Line(data["coffee"], qty, 10)], post=True)
    assert bal(conn, data, date(2026, 1, 31)) == 5
    assert bal(conn, data, date(2026, 2, 1), reg.START_OF_DAY) == 5
    assert bal(conn, data, date(2026, 2, 1)) == 12
    assert bal(conn, data, date(2026, 3, 1), reg.START_OF_DAY) == 23
    assert bal(conn, data, date(2026, 3, 31), reg.START_OF_DAY) == 23
    assert bal(conn, data, date(2026, 3, 31)) == 36
    rows = reg.turnovers(conn, date(2026, 1, 20), date(2026, 3, 30))
    assert rows[0]["opening"] == 5 and rows[0]["receipt"] == 18 and rows[0]["closing"] == 23


def test_balances_list_skips_zero(conn, data):
    receipt(conn, data, "R-1", 1, 10, product="coffee")
    issue(conn, data, "I-1", 2, 10, product="coffee")
    receipt(conn, data, "R-2", 1, 3, product="tea")
    assert reg.balances(conn) == [
        {"organization_id": data["org"], "warehouse_id": data["main"], "product_id": data["tea"],
         "balance": 3, "amount": 30},
    ]


def test_turnovers(conn, data):
    receipt(conn, data, "R-1", 1, 10)          # до периода
    issue(conn, data, "I-1", 3, 2)             # до периода
    receipt(conn, data, "R-2", 10, 5)          # первый день периода
    issue(conn, data, "I-2", 15, 4)
    issue(conn, data, "I-3", 20, 1)            # последний день периода
    receipt(conn, data, "R-3", 25, 100)        # после периода
    assert reg.turnovers(conn, day(10), day(20)) == [{
        "organization_id": data["org"], "warehouse_id": data["main"], "product_id": data["coffee"],
        "opening": 8, "receipt": 5, "expense": 5, "closing": 8,
        "opening_amount": 80, "receipt_amount": 50, "expense_amount": 50, "closing_amount": 80,
    }]


def test_turnovers_include_items_with_zero_closing(conn, data):
    receipt(conn, data, "R-1", 10, 5)
    issue(conn, data, "I-1", 11, 5)
    rows = reg.turnovers(conn, day(1), day(31))
    assert rows[0]["receipt"] == 5 and rows[0]["expense"] == 5 and rows[0]["closing"] == 0


# --- Запрет минуса и задние числа ---------------------------------------------------

def test_issue_over_balance_is_rejected_and_nothing_is_written(conn, data):
    receipt(conn, data, "R-1", 1, 10)
    with pytest.raises(NegativeBalanceError) as e:
        issue(conn, data, "I-1", 2, 11)
    msg = str(e.value)
    assert "Coffee beans 1 kg" in msg and "Main warehouse" in msg
    assert "Списание I-1" in msg and "02.12.2026" in msg
    assert e.value.shortages[0]["balance"] == -1
    assert conn.execute("SELECT count(*) AS n FROM document WHERE number = 'I-1'").fetchone()["n"] == 0
    assert bal(conn, data) == 10


def test_posting_existing_draft_over_balance_keeps_draft_unposted(conn, data):
    receipt(conn, data, "R-1", 1, 5)
    doc = issue(conn, data, "I-1", 2, 7, post=False)
    with pytest.raises(NegativeBalanceError):
        docs.post(conn, doc)
    assert docs.get_document(conn, doc)["posted"] is False
    assert movements(conn, doc) == []


def test_one_bad_line_rejects_whole_document(conn, data):
    receipt(conn, data, "R-1", 1, 10, product="coffee")
    receipt(conn, data, "R-2", 1, 1, product="tea")
    doc = docs.create_document(conn, ISSUE, "I-1", d(2), data["main"],
                               [Line(data["coffee"], 3), Line(data["tea"], 2)], post=False)
    with pytest.raises(NegativeBalanceError) as e:
        docs.post(conn, doc)
    assert [s["product"] for s in e.value.shortages] == ["Green tea 100 g"]
    assert bal(conn, data) == 10


def test_backdated_issue_before_receipt_is_rejected(conn, data):
    receipt(conn, data, "R-1", 10, 10)
    with pytest.raises(NegativeBalanceError):
        issue(conn, data, "I-1", 5, 3)


def test_backdated_issue_names_the_later_document_that_suffers(conn, data):
    """На свою дату остатка хватает, но позже проведённый расход уйдёт в минус."""
    receipt(conn, data, "R-1", 1, 10)
    issue(conn, data, "I-2", 20, 8)
    with pytest.raises(NegativeBalanceError) as e:
        issue(conn, data, "I-1", 10, 3)
    s = e.value.shortages[0]
    assert (s["number"], s["period"], s["balance"]) == ("I-2", day(20), -1)
    assert "Списание I-2" in str(e.value)
    assert bal(conn, data) == 2


def test_backdated_check_spans_months(conn, data):
    docs.create_document(conn, RECEIPT, "R-1", datetime(2026, 1, 10), data["main"],
                         [Line(data["coffee"], 10, 10)], post=True)
    docs.create_document(conn, ISSUE, "I-2", datetime(2026, 6, 10), data["main"],
                         [Line(data["coffee"], 10)], post=True)
    with pytest.raises(NegativeBalanceError) as e:
        docs.create_document(conn, ISSUE, "I-1", datetime(2026, 3, 10), data["main"],
                             [Line(data["coffee"], 1)], post=True)
    assert e.value.shortages[0]["number"] == "I-2"


# --- Перепроведение и изменение проведённого документа ----------------------------

def test_repost_does_not_duplicate_movements(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10)
    docs.post(conn, doc)
    docs.post(conn, doc)
    assert len(movements(conn, doc)) == 1
    assert bal(conn, data) == 10


def test_edit_posted_document_rebuilds_movements(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10)
    docs.update_document(conn, doc, lines=[Line(data["tea"], 3, 10)])
    assert [(m["product_id"], m["quantity"]) for m in movements(conn, doc)] == [(data["tea"], 3)]
    assert bal(conn, data) == 0
    assert bal(conn, data, product="tea") == 3


def test_edit_posted_document_date_moves_movements(conn, data):
    doc = receipt(conn, data, "R-1", 10, 10)
    docs.update_document(conn, doc, doc_date=d(3))
    assert movements(conn, doc)[0]["period"] == day(3)
    assert bal(conn, data, day(5)) == 10


def test_edit_posted_document_warehouse_moves_balance(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10)
    docs.update_document(conn, doc, warehouse_id=data["branch"])
    assert bal(conn, data) == 0
    assert bal(conn, data, wh="branch") == 10


def test_reducing_consumed_receipt_is_rejected_and_document_unchanged(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10)
    issue(conn, data, "I-1", 2, 8)
    with pytest.raises(NegativeBalanceError) as e:
        docs.update_document(conn, doc, lines=[Line(data["coffee"], 5, 10)])
    assert e.value.shortages[0]["number"] == "I-1"
    assert docs.get_document(conn, doc)["lines"][0]["quantity"] == 10
    assert movements(conn, doc)[0]["quantity"] == 10
    assert bal(conn, data) == 2


def test_moving_receipt_after_its_issue_is_rejected(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10)
    issue(conn, data, "I-1", 5, 10)
    with pytest.raises(NegativeBalanceError):
        docs.update_document(conn, doc, doc_date=d(6))
    got = docs.get_document(conn, doc)
    assert (got["doc_day"], got["day_order"]) == (day(1), 1)
    assert movements(conn, doc)[0]["period"] == day(1)


def test_edit_draft_does_not_create_movements(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10, post=False)
    docs.update_document(conn, doc, lines=[Line(data["coffee"], 20, 10)])
    assert movements(conn, doc) == []


# --- Отмена проведения --------------------------------------------------------------

def test_unpost_removes_movements(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10)
    docs.unpost(conn, doc)
    assert movements(conn, doc) == []
    assert docs.get_document(conn, doc)["posted"] is False
    assert bal(conn, data) == 0


def test_unpost_issue_restores_balance(conn, data):
    receipt(conn, data, "R-1", 1, 10)
    doc = issue(conn, data, "I-1", 2, 4)
    docs.unpost(conn, doc)
    assert bal(conn, data) == 10


def test_unpost_receipt_needed_by_later_issue_is_rejected(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10)
    issue(conn, data, "I-1", 2, 4)
    with pytest.raises(NegativeBalanceError) as e:
        docs.unpost(conn, doc)
    assert e.value.shortages[0]["number"] == "I-1"
    assert docs.get_document(conn, doc)["posted"] is True
    assert bal(conn, data) == 6


def test_post_again_after_unpost(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10)
    docs.unpost(conn, doc)
    docs.post(conn, doc)
    assert bal(conn, data) == 10


# --- Итоги по месяцам совпадают с движениями ------------------------------------------

def test_monthly_totals_match_movements_after_many_operations(conn, data):
    r1 = docs.create_document(conn, RECEIPT, "R-1", datetime(2026, 1, 31), data["main"],
                              [Line(data["coffee"], 10, 10), Line(data["tea"], 4, 10)], post=True)
    i1 = docs.create_document(conn, ISSUE, "I-1", datetime(2026, 2, 1), data["main"],
                              [Line(data["coffee"], 3)], post=True)
    docs.update_document(conn, r1, doc_date=datetime(2026, 1, 5))
    docs.update_document(conn, i1, doc_date=datetime(2026, 3, 1), lines=[Line(data["tea"], 4)])
    docs.update_document(conn, r1, warehouse_id=data["main"], lines=[Line(data["tea"], 4, 10)])
    docs.unpost(conn, i1)
    docs.post(conn, i1)
    totals = conn.execute(
        "SELECT month, warehouse_id, product_id, receipt, expense FROM reg_stock_totals ORDER BY 1, 2, 3"
    ).fetchall()
    expected = conn.execute(
        """SELECT date_trunc('month', period)::date AS month, warehouse_id, product_id,
                  coalesce(sum(quantity) FILTER (WHERE movement = 'receipt'), 0) AS receipt,
                  coalesce(sum(quantity) FILTER (WHERE movement = 'expense'), 0) AS expense
           FROM reg_stock_movement GROUP BY 1, 2, 3 ORDER BY 1, 2, 3"""
    ).fetchall()
    assert totals == expected
    assert len(totals) == 2  # пустые строки итогов удаляются


# --- Прочее -----------------------------------------------------------------

def test_document_without_lines_is_rejected(conn, data):
    with pytest.raises(DocumentError):
        docs.create_document(conn, RECEIPT, "R-1", d(1), data["main"], [])


def test_parallel_issues_cannot_both_take_last_stock(conn, other_conn, data):
    """Два пользователя одновременно списывают больше половины остатка: проходит только один.

    Повторяем 20 раундов, чтобы гонка проявилась, если блокировки не работают.
    """
    for rnd in range(20):
        # Доводим остаток до 10; каждый пытается списать 8 — двоим не хватит.
        receipt(conn, data, f"R-{rnd}", 1, 10 - bal(conn, data))
        a = issue(conn, data, f"IA-{rnd}", 2, 8, post=False)
        b = issue(conn, data, f"IB-{rnd}", 2, 8, post=False)
        barrier = threading.Barrier(2)
        errors = []

        def run(c, doc):
            barrier.wait()
            try:
                docs.post(c, doc)
            except NegativeBalanceError as e:
                errors.append(e)

        threads = [threading.Thread(target=run, args=(conn, a)),
                   threading.Thread(target=run, args=(other_conn, b))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(errors) == 1, f"раунд {rnd}"
        assert bal(conn, data) == 2


def test_parallel_document_creation_gets_unique_day_numbers(conn, other_conn, data):
    barrier = threading.Barrier(2)
    failures = []

    def run(c, prefix):
        barrier.wait()
        try:
            for n in range(15):
                docs.create_document(c, RECEIPT, f"{prefix}-{n}", d(7), data["main"],
                                     [Line(data["coffee"], 1, 10)], post=True)
        except Exception as e:  # noqa: BLE001
            failures.append(e)

    threads = [threading.Thread(target=run, args=(conn, "A")),
               threading.Thread(target=run, args=(other_conn, "B"))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert failures == []
    assert [r["day_order"] for r in docs.list_day(conn, day(7))] == list(range(1, 31))


def test_parallel_issues_in_different_months_cannot_both_take_stock(conn, other_conn, data):
    """То же, но расходы в разных месяцах: строки итогов разные, защищает только блокировка пары."""
    for rnd in range(20):
        docs.create_document(conn, RECEIPT, f"R-{rnd}", datetime(2026, 1, 10), data["main"],
                             [Line(data["coffee"], 10 - bal(conn, data), 10)], post=True)
        a = docs.create_document(conn, ISSUE, f"IA-{rnd}", datetime(2026, 2, 10), data["main"],
                                 [Line(data["coffee"], 8)])
        b = docs.create_document(conn, ISSUE, f"IB-{rnd}", datetime(2026, 3, 10), data["main"],
                                 [Line(data["coffee"], 8)])
        barrier = threading.Barrier(2)
        errors = []

        def run(c, doc):
            barrier.wait()
            try:
                docs.post(c, doc)
            except NegativeBalanceError as e:
                errors.append(e)

        threads = [threading.Thread(target=run, args=(conn, a)),
                   threading.Thread(target=run, args=(other_conn, b))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(errors) == 1, f"раунд {rnd}"
        assert bal(conn, data) == 2



# --- Остатки отдельно по организациям -----------------------------------------------------

def test_organizations_have_separate_stock_on_shared_warehouse(conn, data):
    """Расход одной организации не может списать товар, пришедший на другую, даже на общем складе."""
    other = organizations.create_organization(conn, "Dubois Trade")
    docs.create_document(conn, RECEIPT, None, d(1), data["main"], [Line(data["coffee"], 10, 10)],
                         post=True, organization_id=data["org"])
    with pytest.raises(NegativeBalanceError) as e:
        docs.create_document(conn, ISSUE, None, d(2), data["main"], [Line(data["coffee"], 1)],
                             post=True, organization_id=other)
    s = e.value.shortages[0]
    assert s["organization"] == "Dubois Trade" and s["number"] == "ДТ-СП-2026-000001"
    assert "Организация «Dubois Trade»" in str(e.value)

    docs.create_document(conn, RECEIPT, None, d(2), data["main"], [Line(data["coffee"], 4, 10)],
                         post=True, organization_id=other)
    docs.create_document(conn, ISSUE, None, d(3), data["main"], [Line(data["coffee"], 4)],
                         post=True, organization_id=other)
    assert reg.balance(conn, data["main"], data["coffee"], organization_id=data["org"]) == 10
    assert reg.balance(conn, data["main"], data["coffee"], organization_id=other) == 0
    assert reg.balance(conn, data["main"], data["coffee"]) == 10  # всего по складу


def test_balances_and_turnovers_by_organization(conn, data):
    other = organizations.create_organization(conn, "Dubois Trade")
    for org, qty in ((data["org"], 10), (other, 3)):
        docs.create_document(conn, RECEIPT, None, d(1), data["main"], [Line(data["coffee"], qty, 10)],
                             post=True, organization_id=org)
    rows = reg.balances(conn)
    assert [(r["organization_id"], r["balance"]) for r in rows] == [(data["org"], 10), (other, 3)]
    assert [r["balance"] for r in reg.balances(conn, organization_id=other)] == [3]
    t = reg.turnovers(conn, day(1), day(31), organization_id=data["org"])
    assert len(t) == 1 and t[0]["receipt"] == 10
