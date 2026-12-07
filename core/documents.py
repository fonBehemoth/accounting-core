"""Документы «Приход товаров» и «Расход товаров» и их проведение.

Жизненный цикл как в 1С:
- записать (черновик, движений нет);
- провести — сформировать движения регистра «Остатки товаров»;
- перепровести — заново сформировать движения (старые удаляются целиком);
- отменить проведение — удалить движения;
- изменить проведённый документ — он перепроводится в той же транзакции.
Любая ошибка (например, нехватка товара) откатывает операцию целиком:
документ и регистр остаются в прежнем состоянии.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import psycopg

from . import register
from .errors import DocumentError

RECEIPT = "receipt"  # Приход товаров
ISSUE = "issue"      # Расход товаров


@dataclass(frozen=True)
class Line:
    product_id: int
    quantity: Decimal | int | str


def create_document(conn: psycopg.Connection, doc_type: str, number: str, doc_date: datetime,
                    warehouse_id: int, lines: list[Line], post: bool = False) -> int:
    with conn.transaction():
        doc_id = conn.execute(
            "INSERT INTO document (doc_type, number, doc_date, warehouse_id) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (doc_type, number, doc_date, warehouse_id),
        ).fetchone()["id"]
        _write_lines(conn, doc_id, lines)
        if post:
            _post(conn, doc_id)
    return doc_id


def update_document(conn, doc_id: int, *, doc_date: datetime | None = None,
                    warehouse_id: int | None = None, lines: list[Line] | None = None) -> None:
    """Изменяет документ. Если он проведён — перепроводит."""
    with conn.transaction():
        doc = _lock(conn, doc_id)
        conn.execute(
            "UPDATE document SET doc_date = %s, warehouse_id = %s WHERE id = %s",
            (doc_date or doc["doc_date"], warehouse_id or doc["warehouse_id"], doc_id),
        )
        if lines is not None:
            conn.execute("DELETE FROM document_line WHERE document_id = %s", (doc_id,))
            _write_lines(conn, doc_id, lines)
        if doc["posted"]:
            _post(conn, doc_id)


def post(conn, doc_id: int) -> None:
    """Провести или перепровести документ."""
    with conn.transaction():
        _lock(conn, doc_id)
        _post(conn, doc_id)


def unpost(conn, doc_id: int) -> None:
    """Отменить проведение: удалить движения документа."""
    with conn.transaction():
        _lock(conn, doc_id)
        register.write_movements(conn, doc_id, [])
        conn.execute("UPDATE document SET posted = false WHERE id = %s", (doc_id,))


def get_document(conn, doc_id: int) -> dict:
    doc = conn.execute("SELECT * FROM document WHERE id = %s", (doc_id,)).fetchone()
    if doc is None:
        raise DocumentError(f"Документ {doc_id} не найден")
    doc["lines"] = conn.execute(
        "SELECT line_no, product_id, quantity FROM document_line "
        "WHERE document_id = %s ORDER BY line_no",
        (doc_id,),
    ).fetchall()
    return doc


def _lock(conn, doc_id: int) -> dict:
    doc = conn.execute("SELECT * FROM document WHERE id = %s FOR UPDATE", (doc_id,)).fetchone()
    if doc is None:
        raise DocumentError(f"Документ {doc_id} не найден")
    return doc


def _write_lines(conn, doc_id: int, lines: list[Line]) -> None:
    if not lines:
        raise DocumentError("В документе нет строк")
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO document_line (document_id, line_no, product_id, quantity) "
            "VALUES (%s, %s, %s, %s)",
            [(doc_id, i, ln.product_id, Decimal(str(ln.quantity))) for i, ln in enumerate(lines, 1)],
        )


def _post(conn, doc_id: int) -> None:
    """Обработка проведения: строки документа -> движения регистра."""
    doc = get_document(conn, doc_id)
    kind = register.RECEIPT if doc["doc_type"] == RECEIPT else register.EXPENSE
    movements = [
        register.Movement(kind, doc["doc_date"], doc["warehouse_id"], ln["product_id"], ln["quantity"])
        for ln in doc["lines"]
    ]
    register.write_movements(conn, doc_id, movements)
    conn.execute("UPDATE document SET posted = true WHERE id = %s", (doc_id,))
