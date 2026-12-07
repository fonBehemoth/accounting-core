import threading
from datetime import datetime
from decimal import Decimal

import pytest

from core import documents as docs
from core import register as reg
from core.documents import ISSUE, RECEIPT, Line
from core.errors import DocumentError, NegativeBalanceError
from tests.conftest import d


def movements(conn, doc_id):
    return conn.execute(
        "SELECT movement, period, warehouse_id, product_id, quantity "
        "FROM reg_stock_movement WHERE recorder_id = %s ORDER BY line_no",
        (doc_id,),
    ).fetchall()


def receipt(conn, data, number, day, qty, product="coffee", wh="main", post=True):
    return docs.create_document(conn, RECEIPT, number, d(day), data[wh],
                                [Line(data[product], qty)], post=post)


def issue(conn, data, number, day, qty, product="coffee", wh="main", post=True):
    return docs.create_document(conn, ISSUE, number, d(day), data[wh],
                                [Line(data[product], qty)], post=post)


# --- Проведение ---------------------------------------------------------------

def test_draft_has_no_movements(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10, post=False)
    assert movements(conn, doc) == []
    assert docs.get_document(conn, doc)["posted"] is False
    assert reg.balance(conn, data["main"], data["coffee"]) == 0


def test_receipt_posting_creates_receipt_movements(conn, data):
    doc = docs.create_document(conn, RECEIPT, "R-1", d(1), data["main"],
                               [Line(data["coffee"], 10), Line(data["tea"], "2.5")], post=True)
    assert movements(conn, doc) == [
        {"movement": "receipt", "period": d(1), "warehouse_id": data["main"],
         "product_id": data["coffee"], "quantity": Decimal("10")},
        {"movement": "receipt", "period": d(1), "warehouse_id": data["main"],
         "product_id": data["tea"], "quantity": Decimal("2.5")},
    ]
    assert docs.get_document(conn, doc)["posted"] is True
    assert reg.balance(conn, data["main"], data["coffee"]) == 10
    assert reg.balance(conn, data["main"], data["tea"]) == Decimal("2.5")


def test_issue_posting_reduces_balance(conn, data):
    receipt(conn, data, "R-1", 1, 10)
    doc = issue(conn, data, "I-1", 2, 4)
    assert movements(conn, doc)[0]["movement"] == "expense"
    assert reg.balance(conn, data["main"], data["coffee"]) == 6


def test_issue_exactly_to_zero_is_allowed(conn, data):
    receipt(conn, data, "R-1", 1, 10)
    issue(conn, data, "I-1", 2, 10)
    assert reg.balance(conn, data["main"], data["coffee"]) == 0


def test_balances_are_separate_per_warehouse(conn, data):
    receipt(conn, data, "R-1", 1, 10, wh="main")
    with pytest.raises(NegativeBalanceError):
        issue(conn, data, "I-1", 2, 1, wh="branch")


# --- Запрет минуса --------------------------------------------------------------

def test_issue_over_balance_is_rejected_and_nothing_is_written(conn, data):
    receipt(conn, data, "R-1", 1, 10)
    with pytest.raises(NegativeBalanceError) as e:
        issue(conn, data, "I-1", 2, 11)
    assert "Coffee beans 1 kg" in str(e.value)
    assert e.value.shortages[0]["balance"] == -1
    # Транзакция откатана целиком: документа нет, движений нет.
    assert conn.execute("SELECT count(*) AS n FROM document WHERE number = 'I-1'").fetchone()["n"] == 0
    assert reg.balance(conn, data["main"], data["coffee"]) == 10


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
    assert reg.balance(conn, data["main"], data["coffee"]) == 10


def test_backdated_issue_before_receipt_is_rejected(conn, data):
    """Текущего остатка хватает, но на дату расхода товара ещё не было."""
    receipt(conn, data, "R-1", 10, 10)
    with pytest.raises(NegativeBalanceError):
        issue(conn, data, "I-1", 5, 3)


def test_backdated_issue_that_breaks_later_issue_is_rejected(conn, data):
    """На свою дату остатка хватает, но позже проведённый расход уйдёт в минус."""
    receipt(conn, data, "R-1", 1, 10)
    issue(conn, data, "I-2", 20, 8)
    with pytest.raises(NegativeBalanceError):
        issue(conn, data, "I-1", 10, 3)
    assert reg.balance(conn, data["main"], data["coffee"]) == 2


def test_same_date_order_follows_document_creation(conn, data):
    """Одинаковая дата и время: раньше идёт документ, созданный раньше (момент = дата + документ)."""
    receipt(conn, data, "R-1", 1, 10)
    issue_doc = issue(conn, data, "I-1", 5, 4, post=False)
    receipt_doc = receipt(conn, data, "R-2", 5, 4, post=False)
    docs.post(conn, receipt_doc)
    docs.post(conn, issue_doc)  # остаток до момента расхода: 10, хватает
    assert reg.balance(conn, data["main"], data["coffee"], at=d(5)) == 10

    # Без начального прихода расход, созданный раньше прихода той же датой, не проходит.
    tea_issue = issue(conn, data, "I-2", 6, 1, product="tea", post=False)
    receipt(conn, data, "R-3", 6, 1, product="tea")
    with pytest.raises(NegativeBalanceError):
        docs.post(conn, tea_issue)


# --- Перепроведение и изменение проведённого документа ----------------------------

def test_repost_does_not_duplicate_movements(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10)
    docs.post(conn, doc)
    docs.post(conn, doc)
    assert len(movements(conn, doc)) == 1
    assert reg.balance(conn, data["main"], data["coffee"]) == 10


def test_edit_posted_document_rebuilds_movements(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10)
    docs.update_document(conn, doc, lines=[Line(data["tea"], 3)])
    assert [(m["product_id"], m["quantity"]) for m in movements(conn, doc)] == [(data["tea"], 3)]
    assert reg.balance(conn, data["main"], data["coffee"]) == 0
    assert reg.balance(conn, data["main"], data["tea"]) == 3


def test_edit_posted_document_date_moves_movements(conn, data):
    doc = receipt(conn, data, "R-1", 10, 10)
    docs.update_document(conn, doc, doc_date=d(3))
    assert movements(conn, doc)[0]["period"] == d(3)
    assert reg.balance(conn, data["main"], data["coffee"], at=d(5)) == 10


def test_edit_posted_document_warehouse_moves_balance(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10)
    docs.update_document(conn, doc, warehouse_id=data["branch"])
    assert reg.balance(conn, data["main"], data["coffee"]) == 0
    assert reg.balance(conn, data["branch"], data["coffee"]) == 10


def test_reducing_consumed_receipt_is_rejected_and_document_unchanged(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10)
    issue(conn, data, "I-1", 2, 8)
    with pytest.raises(NegativeBalanceError):
        docs.update_document(conn, doc, lines=[Line(data["coffee"], 5)])
    assert docs.get_document(conn, doc)["lines"][0]["quantity"] == 10
    assert movements(conn, doc)[0]["quantity"] == 10
    assert reg.balance(conn, data["main"], data["coffee"]) == 2


def test_moving_receipt_after_its_issue_is_rejected(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10)
    issue(conn, data, "I-1", 5, 10)
    with pytest.raises(NegativeBalanceError):
        docs.update_document(conn, doc, doc_date=d(6))
    assert movements(conn, doc)[0]["period"] == d(1)


def test_edit_draft_does_not_create_movements(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10, post=False)
    docs.update_document(conn, doc, lines=[Line(data["coffee"], 20)])
    assert movements(conn, doc) == []


# --- Отмена проведения --------------------------------------------------------------

def test_unpost_removes_movements(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10)
    docs.unpost(conn, doc)
    assert movements(conn, doc) == []
    assert docs.get_document(conn, doc)["posted"] is False
    assert reg.balance(conn, data["main"], data["coffee"]) == 0


def test_unpost_issue_restores_balance(conn, data):
    receipt(conn, data, "R-1", 1, 10)
    doc = issue(conn, data, "I-1", 2, 4)
    docs.unpost(conn, doc)
    assert reg.balance(conn, data["main"], data["coffee"]) == 10


def test_unpost_receipt_needed_by_later_issue_is_rejected(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10)
    issue(conn, data, "I-1", 2, 4)
    with pytest.raises(NegativeBalanceError):
        docs.unpost(conn, doc)
    assert docs.get_document(conn, doc)["posted"] is True
    assert reg.balance(conn, data["main"], data["coffee"]) == 6


def test_post_again_after_unpost(conn, data):
    doc = receipt(conn, data, "R-1", 1, 10)
    docs.unpost(conn, doc)
    docs.post(conn, doc)
    assert reg.balance(conn, data["main"], data["coffee"]) == 10


# --- Остатки на дату и обороты ---------------------------------------------------------

def test_balance_at_date(conn, data):
    receipt(conn, data, "R-1", 1, 10)
    issue(conn, data, "I-1", 5, 3)
    receipt(conn, data, "R-2", 9, 7)
    assert reg.balance(conn, data["main"], data["coffee"], at=datetime(2026, 11, 30)) == 0
    assert reg.balance(conn, data["main"], data["coffee"], at=d(1)) == 10  # момент включительно
    assert reg.balance(conn, data["main"], data["coffee"], at=d(4)) == 10
    assert reg.balance(conn, data["main"], data["coffee"], at=d(5)) == 7
    assert reg.balance(conn, data["main"], data["coffee"], at=d(31)) == 14
    assert reg.balance(conn, data["main"], data["coffee"]) == 14


def test_balances_list_skips_zero(conn, data):
    receipt(conn, data, "R-1", 1, 10, product="coffee")
    issue(conn, data, "I-1", 2, 10, product="coffee")
    receipt(conn, data, "R-2", 1, 3, product="tea")
    assert reg.balances(conn) == [
        {"warehouse_id": data["main"], "product_id": data["tea"], "balance": 3},
    ]


def test_turnovers(conn, data):
    receipt(conn, data, "R-1", 1, 10)          # до периода
    issue(conn, data, "I-1", 3, 2)             # до периода
    receipt(conn, data, "R-2", 10, 5)          # в периоде
    issue(conn, data, "I-2", 15, 4)            # в периоде
    issue(conn, data, "I-3", 20, 1)            # в периоде (последний день)
    receipt(conn, data, "R-3", 25, 100)        # после периода
    rows = reg.turnovers(conn, d(10, 0), d(20, 23))
    assert rows == [{
        "warehouse_id": data["main"], "product_id": data["coffee"],
        "opening": 8, "receipt": 5, "expense": 5, "closing": 8,
    }]


def test_turnovers_include_items_with_zero_closing(conn, data):
    receipt(conn, data, "R-1", 10, 5)
    issue(conn, data, "I-1", 11, 5)
    rows = reg.turnovers(conn, d(1), d(31))
    assert rows[0]["receipt"] == 5 and rows[0]["expense"] == 5 and rows[0]["closing"] == 0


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
        receipt(conn, data, f"R-{rnd}", 1, 10 - reg.balance(conn, data["main"], data["coffee"]))
        need = 8
        a = issue(conn, data, f"IA-{rnd}", 2, need, post=False)
        b = issue(conn, data, f"IB-{rnd}", 2, need, post=False)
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
        assert reg.balance(conn, data["main"], data["coffee"]) == 2
