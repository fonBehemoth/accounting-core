import pytest

from core import organizations as orgs
from core import documents as docs
from core.documents import RECEIPT, Line
from core.organizations import OrganizationError
from core.numbering import NumberingError
from tests.conftest import d


@pytest.mark.parametrize("name, prefix", [
    ("Keller Logistics", "КЛ"),
    ("Dubois Trade SARL", "ДТ"),
    ("ТОВ «Альфа Трейд»", "АТ"),
    ("ФОП Clara Dubois", "КД"),
    ("Microsoft", "МІ"),
    ("Атлант", "АТ"),
    ("Північний Вітер Плюс", "ПВ"),
])
def test_suggest_prefix(conn, name, prefix):
    assert orgs.suggest_prefix(conn, name) == prefix


def test_suggest_skips_taken_prefixes(conn):
    orgs.create_organization(conn, "Keller Logistics")              # КЛ
    assert orgs.suggest_prefix(conn, "Keller Logistik GmbH") == "КЛО"
    orgs.create_organization(conn, "Keller Logistik GmbH")          # КЛО
    assert orgs.suggest_prefix(conn, "Kim Leasing") == "КЛЕ"


def test_suggest_prefix_for_empty_name_fails(conn):
    with pytest.raises(OrganizationError):
        orgs.suggest_prefix(conn, "LLC ---")


def test_create_with_own_prefix_and_validation(conn):
    org = orgs.create_organization(conn, "Clara Dubois", "кд")
    assert orgs.get_organization(conn, org)["prefix"] == "КД"
    with pytest.raises(OrganizationError, match="уже занят"):
        orgs.create_organization(conn, "Other", "КД")
    with pytest.raises(NumberingError):
        orgs.create_organization(conn, "Other", "KD")  # латиница
    with pytest.raises(OrganizationError):
        orgs.create_organization(conn, "  ")


def test_prefix_locked_after_first_document(conn, data):
    org = data["org"]
    orgs.update_organization(conn, org, "Keller Logistics", "КЕЛ")   # документов нет — можно
    docs.create_document(conn, RECEIPT, None, d(1), data["main"], [Line(data["coffee"], 1, 10)])
    assert orgs.get_organization(conn, org)["has_documents"] is True
    with pytest.raises(OrganizationError, match="не может быть изменён"):
        orgs.update_organization(conn, org, "Keller Logistics", "КЛ")
    orgs.update_organization(conn, org, "Keller Logistics GmbH", "КЕЛ")  # название менять можно
    assert orgs.get_organization(conn, org)["name"] == "Keller Logistics GmbH"
