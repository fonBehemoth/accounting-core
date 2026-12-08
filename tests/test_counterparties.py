import pytest

from core import counterparties as cps
from core import documents as docs
from core.counterparties import CounterpartyError
from core.documents import RECEIPT, Line
from tests.conftest import d


@pytest.mark.parametrize("code", ["14360570", "00032129", "1759013776", " 1436 0570 "])
def test_valid_codes(conn, code):
    assert cps.validate_code(conn, code) == code.replace(" ", "").strip()


@pytest.mark.parametrize("code, message", [
    ("14360571", "ЄДРПОУ"),
    ("1759013775", "РНОКПП"),
    ("123", "8 цифр"),
    ("12345678901", "8 цифр"),
    ("1436057A", "8 цифр"),
])
def test_invalid_codes(conn, code, message):
    with pytest.raises(CounterpartyError, match=message):
        cps.validate_code(conn, code)


def test_empty_code_is_allowed_and_not_unique(conn):
    a = cps.create_counterparty(conn, "Daniel Keller", None)
    b = cps.create_counterparty(conn, "Clara Dubois", "  ")
    assert cps.get_counterparty(conn, a)["code"] is None and cps.get_counterparty(conn, b)["code"] is None


def test_code_is_unique(conn):
    cps.create_counterparty(conn, "Keller Logistics", "14360570")
    with pytest.raises(CounterpartyError, match="Keller Logistics"):
        cps.create_counterparty(conn, "Other", "14360570")
    other = cps.create_counterparty(conn, "Other", "00032129")
    with pytest.raises(CounterpartyError):
        cps.update_counterparty(conn, other, "Other", "14360570")


def test_document_counterparty_set_change_clear(conn, data):
    sup = cps.create_counterparty(conn, "Dubois Supplies")
    doc = docs.create_document(conn, RECEIPT, None, d(1), data["main"], [Line(data["coffee"], 1)],
                               post=True, counterparty_id=sup)
    assert docs.get_document(conn, doc)["counterparty_id"] == sup
    docs.update_document(conn, doc, lines=[Line(data["coffee"], 2)])  # контрагент не меняется
    assert docs.get_document(conn, doc)["counterparty_id"] == sup
    docs.update_document(conn, doc, counterparty_id=None)
    assert docs.get_document(conn, doc)["counterparty_id"] is None
