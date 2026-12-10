from datetime import date
from decimal import Decimal

import pytest

from core import currencies as cur
from core import db, deletion
from core.currencies import CurrencyError
from tests.conftest import TEST_DSN


def test_base_currency_from_installation_country(conn):
    base = cur.base_currency(conn)
    assert (base["code"], base["decimals"]) == ("UAH", 2)
    [row] = cur.list_currencies(conn)
    assert row["is_base"] is True
    assert cur.rate_on(conn, base["id"], date(2026, 12, 1)) == (1, 1)
    with pytest.raises(CurrencyError, match="основная валюта"):
        cur.set_rate(conn, base["id"], date(2026, 12, 1), 40)
    with pytest.raises(deletion.DeletionError, match="Основную валюту"):
        deletion.set_mark(conn, "currency", base["id"], True)


def test_create_currency(conn):
    eur = cur.create_currency(conn, " eur ")
    assert cur.get_currency(conn, eur)["name"] == "Евро"
    with pytest.raises(CurrencyError, match="уже есть"):
        cur.create_currency(conn, "EUR")
    with pytest.raises(CurrencyError, match="три латинские"):
        cur.create_currency(conn, "ЕВР")
    with pytest.raises(CurrencyError, match="наименование"):
        cur.create_currency(conn, "XYZ")
    assert cur.create_currency(conn, "XYZ", "Test unit", 3)
    assert [c["code"] for c in cur.list_currencies(conn)] == ["UAH", "EUR", "XYZ"]


def test_rate_acts_until_next_date(conn):
    usd = cur.create_currency(conn, "USD")
    cur.set_rate(conn, usd, date(2026, 12, 4), "41.5")    # пятница
    cur.set_rate(conn, usd, date(2026, 12, 7), "41.8")    # понедельник
    assert cur.rate_on(conn, usd, date(2026, 12, 6)) == (Decimal("41.5"), 1)  # выходные — курс пятницы
    assert cur.rate_on(conn, usd, date(2026, 12, 7))[0] == Decimal("41.8")
    with pytest.raises(CurrencyError, match="Нет курса USD на 03.12.2026"):
        cur.rate_on(conn, usd, date(2026, 12, 3))
    cur.set_rate(conn, usd, date(2026, 12, 7), "41.9")  # исправление курса
    assert cur.rate_on(conn, usd, date(2026, 12, 8))[0] == Decimal("41.9")
    assert cur.list_currencies(conn)[1]["last_rate"] == Decimal("41.9")
    cur.delete_rate(conn, usd, date(2026, 12, 7))
    assert [r["rate_date"] for r in cur.list_rates(conn, usd)] == [date(2026, 12, 4)]


def test_to_base_with_multiplicity_and_rounding(conn):
    jpy = cur.create_currency(conn, "JPY")
    cur.set_rate(conn, jpy, date(2026, 12, 1), "27.1234", multiplicity=100)
    assert cur.to_base(conn, 1000, jpy, date(2026, 12, 1)) == Decimal("271.23")
    eur = cur.create_currency(conn, "EUR")
    cur.set_rate(conn, eur, date(2026, 12, 1), "48.125")
    assert cur.to_base(conn, "0.1", eur, date(2026, 12, 1)) == Decimal("4.81")   # 4.8125 -> 4.81
    assert cur.to_base(conn, "0.3", eur, date(2026, 12, 1)) == Decimal("14.44")  # 14.4375 -> 14.44
    with pytest.raises(CurrencyError):
        cur.set_rate(conn, eur, date(2026, 12, 2), 0)


def test_unused_currency_can_be_deleted(conn):
    gbp = cur.create_currency(conn, "GBP")
    cur.set_rate(conn, gbp, date(2026, 12, 1), 55)
    deletion.set_mark(conn, "currency", gbp, True)
    result = deletion.delete_marked(conn)
    assert [o["kind"] for o in result["deleted"]] == ["currency"]
    assert [c["code"] for c in cur.list_currencies(conn)] == ["UAH"]


def test_init_schema_creates_base_currency(conn):
    conn.execute("DROP SCHEMA public CASCADE")
    conn.execute("CREATE SCHEMA public")
    assert db.init_schema(conn) is True
    assert cur.base_currency(conn)["code"] == "UAH"
