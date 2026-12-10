from datetime import datetime
import threading

import pytest

from core import db, numbering, organizations
from core import documents as docs
from core.documents import ISSUE, RECEIPT, Line
from core.errors import DocumentError
from core.numbering import NumberingError
from tests.conftest import TEST_DSN, d


def new(conn, data, kind=RECEIPT, number=None, org=None):
    doc_id = docs.create_document(conn, kind, number, d(1), data["main"], [Line(data["coffee"], 1, None if kind == ISSUE else 10)],
                                  organization_id=org)
    return docs.get_document(conn, doc_id)["number"]


def test_country_is_stored_at_creation(conn):
    assert numbering.country(conn) == "UA"


def test_unknown_country_is_rejected(conn):
    with pytest.raises(NumberingError):
        db.create_schema(conn, country="XX")


def test_init_schema_keeps_existing_data_and_country(conn, data):
    assert db.init_schema(conn, country="UA") is False
    assert numbering.country(conn) == "UA"
    assert new(conn, data) == "КЛ-ОП-2026-000001"


def test_numbers_have_type_prefix_and_separate_sequences(conn, data):
    assert [new(conn, data) for _ in range(3)] == ["КЛ-ОП-2026-000001", "КЛ-ОП-2026-000002", "КЛ-ОП-2026-000003"]
    assert new(conn, data, ISSUE) == "КЛ-СП-2026-000001"
    assert new(conn, data) == "КЛ-ОП-2026-000004"


def test_each_organization_has_own_sequence(conn, data):
    other = organizations.create_organization(conn, "Dubois Trade")  # ДТ
    assert new(conn, data, org=data["org"]) == "КЛ-ОП-2026-000001"
    assert new(conn, data, org=other) == "ДТ-ОП-2026-000001"
    assert new(conn, data, org=other) == "ДТ-ОП-2026-000002"
    assert new(conn, data, org=data["org"]) == "КЛ-ОП-2026-000002"


def test_organization_is_required_when_several(conn, data):
    organizations.create_organization(conn, "Dubois Trade")
    with pytest.raises(DocumentError):
        new(conn, data)


def test_imported_numbers_do_not_break_sequence(conn, data):
    """Перенос из другой программы: старые номера сохраняются, нумерация продолжается."""
    assert new(conn, data, number="КЛ-ОП-2026-000120") == "КЛ-ОП-2026-000120"
    assert new(conn, data, number="BAS-77") == "BAS-77"
    assert new(conn, data) == "КЛ-ОП-2026-000121"


def test_parallel_creation_gets_unique_numbers(conn, other_conn, data):
    barrier = threading.Barrier(2)
    got, failures = [], []

    def run(c):
        barrier.wait()
        try:
            for _ in range(10):
                got.append(new(c, data))
        except Exception as e:  # noqa: BLE001
            failures.append(e)

    threads = [threading.Thread(target=run, args=(c,)) for c in (conn, other_conn)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert failures == []
    assert sorted(got) == [f"КЛ-ОП-2026-{n:06d}" for n in range(1, 21)]


@pytest.mark.parametrize("value, expected", [("кл", "КЛ"), (" ДБ ", "ДБ"), ("ЇЖА", "ЇЖА")])
def test_valid_prefixes(conn, value, expected):
    assert numbering.validate_prefix(conn, value) == expected


@pytest.mark.parametrize("value, message", [
    ("К", "2–3 букв"),
    ("КЛМН", "2–3 букв"),
    ("К1", "цифры нельзя"),
    ("O1", "похожа на разрешённую"),  # латинская O раньше цифры
    ("KЛ", "похожа на разрешённую"),   # латинская K
    ("ОO", "похожа на разрешённую"),   # кириллическая О + латинская O
    ("ЫЪ", "не допускается"),
    ("QW", "не допускается"),
])
def test_invalid_prefixes(conn, value, message):
    with pytest.raises(NumberingError) as e:
        numbering.validate_prefix(conn, value)
    assert message in str(e.value)


def test_imported_number_after_counter_started(conn, data):
    assert new(conn, data) == "КЛ-ОП-2026-000001"
    new(conn, data, number="КЛ-ОП-2026-000050")
    assert new(conn, data) == "КЛ-ОП-2026-000051"
    new(conn, data, number="КЛ-ОП-2026-000010")  # меньший номер счётчик не уменьшает
    assert new(conn, data) == "КЛ-ОП-2026-000052"


def test_numbering_starts_again_each_year(conn, data):
    """Год в номере четырьмя цифрами, с нового года нумерация с 1 (Андрей 10.12.2026)."""
    assert new(conn, data) == "КЛ-ОП-2026-000001"
    doc_id = docs.create_document(conn, RECEIPT, None, datetime(2027, 1, 2, 10), data["main"],
                                  [Line(data["coffee"], 1, 10)])
    assert docs.get_document(conn, doc_id)["number"] == "КЛ-ОП-2027-000001"
    assert new(conn, data) == "КЛ-ОП-2026-000002"


def test_moving_to_another_year_gives_new_number(conn, data):
    """Перенос в другой год — новый номер того года, прежний номер сохраняется."""
    first = new(conn, data)
    doc_id = docs.create_document(conn, RECEIPT, None, d(2), data["main"], [Line(data["coffee"], 1, 10)])
    docs.update_document(conn, doc_id, doc_date=datetime(2027, 1, 1, 9))
    moved = docs.get_document(conn, doc_id)
    assert (moved["number"], moved["previous_number"]) == ("КЛ-ОП-2027-000001", "КЛ-ОП-2026-000002")
    docs.update_document(conn, doc_id, doc_date=datetime(2027, 1, 3, 9))  # внутри года номер не меняется
    assert docs.get_document(conn, doc_id)["number"] == "КЛ-ОП-2027-000001"
    assert first == "КЛ-ОП-2026-000001" and new(conn, data) == "КЛ-ОП-2026-000003"
