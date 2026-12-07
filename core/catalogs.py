"""Справочники «Товары» и «Склады»."""
import psycopg

_TABLES = {"product": "catalog_product", "warehouse": "catalog_warehouse"}


def _create(conn: psycopg.Connection, kind: str, code: str, name: str) -> int:
    row = conn.execute(
        f"INSERT INTO {_TABLES[kind]} (code, name) VALUES (%s, %s) RETURNING id",
        (code, name),
    ).fetchone()
    return row["id"]


def create_product(conn, code: str, name: str) -> int:
    return _create(conn, "product", code, name)


def create_warehouse(conn, code: str, name: str) -> int:
    return _create(conn, "warehouse", code, name)


def rename_product(conn, product_id: int, name: str) -> None:
    conn.execute("UPDATE catalog_product SET name = %s WHERE id = %s", (name, product_id))
