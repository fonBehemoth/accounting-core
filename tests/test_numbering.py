import threading

import pytest

from core import db, numbering
from core import documents as docs
from core.documents import ISSUE, RECEIPT, Line
from core.numbering import NumberingError
from tests.conftest import TEST_DSN, d


def new(conn, data, kind=RECEIPT, number=None):
    doc_id = docs.create_document(conn, kind, number, d(1), data["main"], [Line(data["coffee"], 1)])
    return docs.get_document(conn, doc_id)["number"]


def test_country_is_stored_at_creation(conn):
    assert numbering.country(conn) == "UA"


def test_unknown_country_is_rejected(conn):
    with pytest.raises(NumberingError):
        db.create_schema(conn, country="XX")


def test_init_schema_keeps_existing_data_and_country(conn, data):
    assert db.init_schema(conn, country="UA") is False
    assert numbering.country(conn) == "UA"
    assert new(conn, data) == "ПР-000001"


def test_numbers_have_type_prefix_and_separate_sequences(conn, data):
    assert [new(conn, data) for _ in range(3)] == ["ПР-000001", "ПР-000002", "ПР-000003"]
    assert new(conn, data, ISSUE) == "РС-000001"
    assert new(conn, data) == "ПР-000004"


def test_imported_numbers_do_not_break_sequence(conn, data):
    """Перенос из другой программы: старые номера сохраняются, нумерация продолжается."""
    assert new(conn, data, number="ПР-000120") == "ПР-000120"
    assert new(conn, data, number="BAS-77") == "BAS-77"
    assert new(conn, data) == "ПР-000121"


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
    assert sorted(got) == [f"ПР-{n:06d}" for n in range(1, 21)]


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
