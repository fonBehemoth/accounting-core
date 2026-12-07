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


def create_schema(conn: psycopg.Connection) -> None:
    """Удаляет и создаёт все таблицы прототипа заново."""
    with conn.transaction():
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))


def schema_exists(conn: psycopg.Connection) -> bool:
    row = conn.execute("SELECT to_regclass('public.document') IS NOT NULL AS ok").fetchone()
    return row["ok"]


def init_schema(conn: psycopg.Connection) -> bool:
    """Создаёт таблицы, если базы ещё нет. Существующие данные не трогает.

    Возвращает True, если таблицы были созданы.
    """
    if schema_exists(conn):
        return False
    with conn.transaction():
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
    return True
