import pytest
from datetime import date

from core import counterparties as cps
from core import documents as docs
from core.counterparties import CounterpartyError, PossibleDuplicateError
from core.documents import ISSUE, PURCHASE, RECEIPT, SALE, Line
from core.errors import DocumentError
from core.names import similar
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
    ("", "Укажите код"),
    (None, "Укажите код"),
])
def test_invalid_codes(conn, code, message):
    with pytest.raises(CounterpartyError, match=message):
        cps.validate_code(conn, code)


def test_code_is_required(conn):
    with pytest.raises(CounterpartyError, match="Укажите код"):
        cps.create_counterparty(conn, "Daniel Keller", None)


# --- Похожие названия --------------------------------------------------------------------

@pytest.mark.parametrize("a, b, expected", [
    ("Keller Logistics", "Keller Logistics LLC", True),     # правовая форма
    ("ТОВ «Альфа Трейд»", "Альфа Трейд", True),             # кавычки и ТОВ
    ("Keller Logistics", "keller logistics", True),         # регистр
    ("Keller Logistics", "Keller Logistik", True),          # опечатка
    ("Keller Logistics", "Dubois Trade", False),
    ("Keller Logistics", "Keller Packaging", False),
    ("ФОП Daniel Keller", "Daniel Keller", True),
])
def test_similar_names(a, b, expected):
    assert similar(a, b) is expected


def test_duplicate_code_requires_confirmation(conn):
    first = cps.create_counterparty(conn, "Daniel Keller (FOP)", "1759013776")
    with pytest.raises(PossibleDuplicateError) as e:
        cps.create_counterparty(conn, "Private person D.K.", "1759013776")
    assert [(m["name"], m["reason"]) for m in e.value.matches] == [("Daniel Keller (FOP)", "code")]
    assert "Всё равно сохранить?" in str(e.value)
    assert len(cps.list_counterparties(conn)) == 1  # без подтверждения ничего не создано
    second = cps.create_counterparty(conn, "Private person D.K.", "1759013776", allow_duplicate=True)
    assert {c["id"] for c in cps.list_counterparties(conn)} == {first, second}


def test_similar_name_requires_confirmation(conn):
    cps.create_counterparty(conn, "Keller Logistics", "14360570")
    with pytest.raises(PossibleDuplicateError) as e:
        cps.create_counterparty(conn, "Keller Logistics LLC", "00032129")
    assert e.value.matches[0]["reason"] == "name" and "похожее название" in str(e.value)
    cps.create_counterparty(conn, "Keller Logistics LLC", "00032129", allow_duplicate=True)
    cps.create_counterparty(conn, "Dubois Trade", "1759013776")  # непохожее — без вопросов


def test_code_and_name_match_reported_once(conn):
    cps.create_counterparty(conn, "Keller Logistics", "14360570")
    with pytest.raises(PossibleDuplicateError) as e:
        cps.create_counterparty(conn, "Keller Logistics", "14360570")
    assert [m["reason"] for m in e.value.matches] == ["code"]


def test_update_asks_only_about_changes(conn):
    cps.create_counterparty(conn, "Keller Logistics", "14360570")
    other = cps.create_counterparty(conn, "Keller Logistics LLC", "00032129", allow_duplicate=True)
    cps.update_counterparty(conn, other, "Keller Logistics LLC", "00032129")  # ничего не поменяли — без вопросов
    with pytest.raises(PossibleDuplicateError):
        cps.update_counterparty(conn, other, "Keller Logistics LLC", "14360570")  # новый повтор кода
    assert cps.get_counterparty(conn, other)["code"] == "00032129"
    cps.update_counterparty(conn, other, "Keller Logistics LLC", "14360570", allow_duplicate=True)
    assert cps.get_counterparty(conn, other)["code"] == "14360570"


# --- Контрагент в документах ---------------------------------------------------------------

def test_counterparty_required_in_purchase_and_sale(conn, data):
    sup = cps.create_counterparty(conn, "Dubois Supplies", "14360570")
    for kind in (PURCHASE, SALE):
        with pytest.raises(DocumentError, match="обязателен"):
            docs.create_document(conn, kind, None, d(1), data["main"], [Line(data["coffee"], 1)])
    doc = docs.create_document(conn, PURCHASE, None, d(1), data["main"], [Line(data["coffee"], 5, 10)],
                               post=True, counterparty_id=sup)
    assert docs.get_document(conn, doc)["number"] == "КЛ-ПН-2026-000001"
    sale = docs.create_document(conn, SALE, None, d(2), data["main"], [Line(data["coffee"], 2, 10)],
                                post=True, counterparty_id=sup)
    assert docs.get_document(conn, sale)["number"] == "КЛ-ВН-2026-000001"
    with pytest.raises(DocumentError, match="обязателен"):
        docs.update_document(conn, doc, counterparty_id=None)


def test_counterparty_not_allowed_in_stock_in_and_write_off(conn, data):
    sup = cps.create_counterparty(conn, "Dubois Supplies", "14360570")
    for kind in (RECEIPT, ISSUE):
        with pytest.raises(DocumentError, match="не указывается"):
            docs.create_document(conn, kind, None, d(1), data["main"], [Line(data["coffee"], 1)],
                                 counterparty_id=sup)


def test_counterparty_can_change_in_posted_document(conn, data):
    a = cps.create_counterparty(conn, "Dubois Supplies", "14360570")
    b = cps.create_counterparty(conn, "Keller Import", "00032129")
    doc = docs.create_document(conn, PURCHASE, None, d(1), data["main"], [Line(data["coffee"], 1, 10)],
                               post=True, counterparty_id=a)
    docs.update_document(conn, doc, lines=[Line(data["coffee"], 2, 10)])  # контрагент не меняется
    assert docs.get_document(conn, doc)["counterparty_id"] == a
    docs.update_document(conn, doc, counterparty_id=b)
    got = docs.get_document(conn, doc)
    assert got["counterparty_id"] == b and got["posted"] is True


def test_purchase_and_sale_move_stock(conn, data):
    sup = cps.create_counterparty(conn, "Dubois Supplies", "14360570")
    from core import register as reg
    docs.create_document(conn, PURCHASE, None, d(1), data["main"], [Line(data["coffee"], 5, 10)],
                         post=True, counterparty_id=sup)
    docs.create_document(conn, SALE, None, d(2), data["main"], [Line(data["coffee"], 3, 10)],
                         post=True, counterparty_id=sup)
    assert reg.balance(conn, data["main"], data["coffee"]) == 2


# --- Иностранные контрагенты --------------------------------------------------------------

def test_default_country_is_installation_country(conn):
    c = cps.create_counterparty(conn, "Keller Logistics", "14360570")
    assert cps.get_counterparty(conn, c)["country"] == "UA"


def test_foreign_counterparty_with_own_tax_number(conn):
    c = cps.create_counterparty(conn, "Keller Logistik GmbH", "de 123 456 789", country="de")
    got = cps.get_counterparty(conn, c)
    assert (got["country"], got["code"]) == ("DE", "DE123456789")


@pytest.mark.parametrize("code, message", [
    ("", "налоговый номер"),
    ("X", "2–20"),
    ("DE-123", "2–20"),
    ("ДЕ123", "2–20"),
])
def test_foreign_code_validation(conn, code, message):
    with pytest.raises(CounterpartyError, match=message):
        cps.create_counterparty(conn, "Dubois SARL", code, country="FR")


def test_unknown_country(conn):
    with pytest.raises(CounterpartyError, match="не найдена"):
        cps.create_counterparty(conn, "Somewhere Ltd", "123", country="XX")


def test_same_code_in_different_countries_is_not_a_duplicate(conn):
    cps.create_counterparty(conn, "Keller Logistics", "14360570")
    cps.create_counterparty(conn, "Dubois SARL", "14360570", country="FR")  # без вопросов
    with pytest.raises(PossibleDuplicateError):
        cps.create_counterparty(conn, "Clara Trade", "14360570", country="FR")


def test_change_country_revalidates_code(conn):
    c = cps.create_counterparty(conn, "Clara Dubois", "FR12345678901", country="FR")
    with pytest.raises(CounterpartyError):
        cps.update_counterparty(conn, c, "Clara Dubois", "FR12345678901", country="UA")
    cps.update_counterparty(conn, c, "Clara Dubois", "1759013776", country="UA")
    assert cps.get_counterparty(conn, c)["country"] == "UA"


def test_supplier_document_number_and_duplicate_warning(conn, data):
    from core.errors import DuplicateDocumentError
    sup = cps.create_counterparty(conn, "Dubois Supplies", "14360570")
    other = cps.create_counterparty(conn, "Keller Kaffee GmbH", "DE811234567", country="DE")

    def purchase(cp, number, on=None, confirm=False):
        return docs.create_document(conn, PURCHASE, None, d(5), data["main"], [Line(data["coffee"], 1, 10)],
                                    counterparty_id=cp, supplier_doc_number=number, supplier_doc_date=on,
                                    confirm_duplicate=confirm)

    first = purchase(sup, "ВН-1234", date(2026, 12, 4))
    assert docs.get_document(conn, first)["supplier_doc_number"] == "ВН-1234"
    with pytest.raises(DuplicateDocumentError, match="уже введён"):
        purchase(sup, " вн-1234 ", date(2026, 12, 4))
    purchase(sup, "ВН-1234", date(2027, 1, 4))            # другой год — поставщик начал нумерацию заново
    purchase(other, "ВН-1234")                             # другой поставщик
    second = purchase(sup, "ВН-1234", date(2026, 12, 4), confirm=True)
    docs.update_document(conn, second, doc_date=d(6))      # номер не менялся — повторно не спрашиваем
    with pytest.raises(DocumentError, match="только в поступлении"):
        docs.create_document(conn, RECEIPT, None, d(5), data["main"], [Line(data["coffee"], 1, 10)],
                             supplier_doc_number="1")
