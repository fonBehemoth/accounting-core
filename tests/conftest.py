import os
from datetime import date, datetime

import pytest

from core import catalogs, db, organizations

TEST_DSN = os.environ.get(
    "ACCOUNTING_TEST_DSN", "postgresql://postgres:postgres@localhost:5432/accounting_test"
)


@pytest.fixture
def conn():
    """Чистая база на каждый тест. ВНИМАНИЕ: база ACCOUNTING_TEST_DSN очищается полностью."""
    c = db.connect(TEST_DSN)
    db.create_schema(c)
    yield c
    c.close()


@pytest.fixture
def other_conn(conn):
    c = db.connect(TEST_DSN)
    yield c
    c.close()


@pytest.fixture
def data(conn):
    """Демо-справочники."""
    return {
        "org": organizations.create_organization(conn, "Keller Logistics LLC"),  # префикс КЛ
        "main": catalogs.create_warehouse(conn, "WH-01", "Main warehouse (Keller Logistics)"),
        "branch": catalogs.create_warehouse(conn, "WH-02", "Branch warehouse (Dubois Trade)"),
        "coffee": catalogs.create_product(conn, "P-001", "Coffee beans 1 kg"),
        "tea": catalogs.create_product(conn, "P-002", "Green tea 100 g"),
    }


def d(day: int, hour: int = 12) -> datetime:
    """Дата в декабре 2026 — для краткости в тестах."""
    return datetime(2026, 12, day, hour, 0, 0)


def day(n: int) -> date:
    return date(2026, 12, n)
