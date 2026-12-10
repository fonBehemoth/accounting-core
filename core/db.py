import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

SCHEMA_FILE = Path(__file__).with_name("schema.sql")
DEFAULT_DSN = "postgresql://postgres:postgres@localhost:5432/accounting"


def dsn() -> str:
    return os.environ.get("ACCOUNTING_DSN", DEFAULT_DSN)


def connect(conninfo: str | None = None) -> psycopg.Connection:
    # autocommit: каждая операция ядра сама открывает транзакцию через conn.transaction()
    return psycopg.connect(conninfo or dsn(), row_factory=dict_row, autocommit=True)


def create_schema(conn: psycopg.Connection, country: str | None = None) -> None:
    """Удаляет и создаёт все таблицы заново. Страна — из ACCOUNTING_COUNTRY (по умолчанию UA)."""
    from .numbering import country_from_env, validate_country
    code = validate_country(country or country_from_env())
    with conn.transaction():
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        conn.execute("INSERT INTO settings (key, value) VALUES ('country', %s)", (code,))
        _setup_currency(conn, code)


def schema_exists(conn: psycopg.Connection) -> bool:
    row = conn.execute("SELECT to_regclass('public.document') IS NOT NULL AS ok").fetchone()
    return row["ok"]


def init_schema(conn: psycopg.Connection, country: str | None = None) -> bool:
    """Создаёт таблицы, если базы ещё нет. Существующие данные не трогает.

    Страна установки записывается один раз при создании и дальше не меняется.
    Возвращает True, если таблицы были созданы.
    """
    from .numbering import country_from_env, validate_country
    if schema_exists(conn):
        return False
    code = validate_country(country or country_from_env())
    with conn.transaction():
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        conn.execute("INSERT INTO settings (key, value) VALUES ('country', %s)", (code,))
        _setup_currency(conn, code)
    return True


def _setup_currency(conn, country_code: str) -> None:
    from .currencies import setup_base_currency
    from .numbering import COUNTRIES
    from .vat import setup_country_rates
    setup_base_currency(conn, COUNTRIES[country_code]["currency"])
    setup_country_rates(conn, COUNTRIES[country_code]["vat_rates"])
    from .rights import setup_builtin_roles
    setup_builtin_roles(conn)
