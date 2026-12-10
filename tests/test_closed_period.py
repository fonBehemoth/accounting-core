from datetime import date, datetime

import pytest

from core import documents as docs
from core import organizations
from core.documents import RECEIPT, ISSUE, ClosedPeriodError, Line
from tests.conftest import d


def test_closed_period_blocks_changes_without_right(conn, data):
    early = docs.create_document(conn, RECEIPT, None, d(3), data["main"], [Line(data["coffee"], 10, 5)], post=True)
    later = docs.create_document(conn, ISSUE, None, d(10), data["main"], [Line(data["coffee"], 1)], post=True)
    organizations.set_closed_until(conn, data["org"], date(2026, 12, 5))
    with pytest.raises(ClosedPeriodError, match="закрыт по 05.12.2026"):
        docs.create_document(conn, RECEIPT, None, d(5), data["main"], [Line(data["coffee"], 1, 5)])
    for action in (lambda: docs.update_document(conn, early, lines=[Line(data["coffee"], 9, 5)]),
                   lambda: docs.unpost(conn, early), lambda: docs.post(conn, early),
                   lambda: docs.set_deletion_mark(conn, early, True),
                   lambda: docs.update_document(conn, later, doc_date=datetime(2026, 12, 4, 9))):  # перенос в закрытый
        with pytest.raises(ClosedPeriodError):
            action()
    docs.update_document(conn, later, lines=[Line(data["coffee"], 2)])  # после даты запрета — можно
    # С правом «Изменение в закрытом периоде» — можно.
    docs.update_document(conn, early, lines=[Line(data["coffee"], 9, 5)], allow_closed=True)
    assert docs.get_document(conn, early)["lines"][0]["quantity"] == 9
    organizations.set_closed_until(conn, data["org"], None)
    docs.post(conn, early)
