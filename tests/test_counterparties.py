import pytest

from core import counterparties as cps
from core import documents as docs
from core.counterparties import CounterpartyError, DuplicateCodeError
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


def test_duplicate_code_requires_confirmation(conn):
    first = cps.create_counterparty(conn, "Daniel Keller (FOP)", "1759013776")
    with pytest.raises(DuplicateCodeError) as e:
        cps.create_counterparty(conn, "Daniel Keller", "1759013776")
    assert [x["name"] for x in e.value.existing] == ["Daniel Keller (FOP)"]
    assert "Всё равно сохранить?" in str(e.value)
    assert len(cps.list_counterparties(conn)) == 1  # без подтверждения ничего не создано

    second = cps.create_counterparty(conn, "Daniel Keller", "1759013776", allow_duplicate_code=True)
    assert {c["id"] for c in cps.find_by_code(conn, "1759013776")} == {first, second}


def test_update_with_duplicate_code_requires_confirmation(conn):
    cps.create_counterparty(conn, "Keller Logistics", "14360570")
    other = cps.create_counterparty(conn, "Other", "00032129")
    with pytest.raises(DuplicateCodeError):
        cps.update_counterparty(conn, other, "Other", "14360570")
    assert cps.get_counterparty(conn, other)["code"] == "00032129"
    cps.update_counterparty(conn, other, "Other", "14360570", allow_duplicate_code=True)
    assert cps.get_counterparty(conn, other)["code"] == "14360570"


def test_saving_own_code_again_is_not_a_duplicate(conn):
    c = cps.create_counterparty(conn, "Keller Logistics", "14360570")
    cps.update_counterparty(conn, c, "Keller Logistics LLC", "14360570")
    assert cps.get_counterparty(conn, c)["name"] == "Keller Logistics LLC"


def test_document_counterparty_set_change_clear(conn, data):
    sup = cps.create_counterparty(conn, "Dubois Supplies")
    doc = docs.create_document(conn, RECEIPT, None, d(1), data["main"], [Line(data["coffee"], 1)],
                               post=True, counterparty_id=sup)
    assert docs.get_document(conn, doc)["counterparty_id"] == sup
    docs.update_document(conn, doc, lines=[Line(data["coffee"], 2)])  # контрагент не меняется
    assert docs.get_document(conn, doc)["counterparty_id"] == sup
    docs.update_document(conn, doc, counterparty_id=None)
    assert docs.get_document(conn, doc)["counterparty_id"] is None
