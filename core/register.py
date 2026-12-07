"""Регистр накопления «Остатки товаров» (вид регистра — остатки).

Измерения: склад, товар. Ресурс: количество.
Движение «приход» увеличивает остаток, «расход» уменьшает.

Порядок событий («момент времени»): дата движения, затем номер документа-регистратора
в общей последовательности. Так документы с одинаковой датой упорядочены однозначно.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import psycopg

from .errors import NegativeBalanceError

RECEIPT = "receipt"
EXPENSE = "expense"


@dataclass(frozen=True)
class Movement:
    movement: str  # RECEIPT или EXPENSE
    period: datetime
    warehouse_id: int
    product_id: int
    quantity: Decimal


def write_movements(conn: psycopg.Connection, recorder_id: int, movements: list[Movement]) -> None:
    """Заменяет набор движений регистратора новым набором и проверяет остатки.

    Вызывается внутри транзакции документа. Пустой список = удалить движения
    (отмена проведения). При уходе остатка в минус бросает NegativeBalanceError,
    транзакция документа должна быть откатана вызывающим кодом.
    """
    old = conn.execute(
        "SELECT warehouse_id, product_id, min(period) AS period "
        "FROM reg_stock_movement WHERE recorder_id = %s GROUP BY 1, 2",
        (recorder_id,),
    ).fetchall()

    # Затронутые пары (склад, товар) и самый ранний момент, с которого меняются остатки.
    affected: dict[tuple[int, int], datetime] = {}
    for r in old:
        affected[(r["warehouse_id"], r["product_id"])] = r["period"]
    for m in movements:
        key = (m.warehouse_id, m.product_id)
        affected[key] = min(affected.get(key, m.period), m.period)

    # Блокируем пары в фиксированном порядке, чтобы параллельные документы
    # по тем же товарам проверялись строго по очереди и без взаимоблокировок.
    for wh, pr in sorted(affected):
        conn.execute("SELECT pg_advisory_xact_lock(%s, %s)", (_lock_key(wh), _lock_key(pr)))

    conn.execute("DELETE FROM reg_stock_movement WHERE recorder_id = %s", (recorder_id,))
    if movements:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO reg_stock_movement "
                "(recorder_id, line_no, period, movement, warehouse_id, product_id, quantity) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                [
                    (recorder_id, i, m.period, m.movement, m.warehouse_id, m.product_id, m.quantity)
                    for i, m in enumerate(movements, start=1)
                ],
            )

    _check_no_negative(conn, affected)


def _lock_key(value: int) -> int:
    # Advisory-блокировка принимает два int4; id укладываем в этот диапазон.
    return value % 2147483647


def _check_no_negative(conn, affected: dict[tuple[int, int], datetime]) -> None:
    """Проверяет, что остаток не уходит в минус ни в одной точке, начиная с изменённого момента.

    Проверяются и более поздние документы: например, задним числом проведённый расход
    или отменённый приход не должны «оголить» уже проведённые позже расходы.
    """
    if not affected:
        return
    keys = list(affected)
    rows = conn.execute(
        """
        WITH dims(warehouse_id, product_id, since) AS (
            SELECT * FROM unnest(%s::bigint[], %s::bigint[], %s::timestamp[])
        ),
        per_moment AS (
            SELECT m.warehouse_id, m.product_id, m.period, m.recorder_id,
                   sum(CASE m.movement WHEN 'receipt' THEN m.quantity ELSE -m.quantity END) AS delta
            FROM reg_stock_movement m
            JOIN dims d USING (warehouse_id, product_id)
            GROUP BY 1, 2, 3, 4
        ),
        running AS (
            SELECT p.*, sum(delta) OVER (
                       PARTITION BY warehouse_id, product_id
                       ORDER BY period, recorder_id) AS balance
            FROM per_moment p
        )
        SELECT DISTINCT ON (r.warehouse_id, r.product_id)
               w.name AS warehouse, pr.name AS product, r.period, r.balance
        FROM running r
        JOIN dims d USING (warehouse_id, product_id)
        JOIN catalog_warehouse w ON w.id = r.warehouse_id
        JOIN catalog_product pr ON pr.id = r.product_id
        WHERE r.period >= d.since AND r.balance < 0
        ORDER BY r.warehouse_id, r.product_id, r.period, r.recorder_id
        """,
        ([k[0] for k in keys], [k[1] for k in keys], [affected[k] for k in keys]),
    ).fetchall()
    if rows:
        raise NegativeBalanceError(rows)


def balances(conn, at: datetime | None = None, warehouse_id: int | None = None,
             product_id: int | None = None) -> list[dict]:
    """Остатки на момент `at` включительно (все движения с датой <= at).

    at=None — текущие остатки с учётом всех движений. Нулевые остатки не выводятся.
    """
    return conn.execute(
        """
        SELECT warehouse_id, product_id,
               sum(CASE movement WHEN 'receipt' THEN quantity ELSE -quantity END) AS balance
        FROM reg_stock_movement
        WHERE (%(at)s::timestamp IS NULL OR period <= %(at)s)
          AND (%(wh)s::bigint IS NULL OR warehouse_id = %(wh)s)
          AND (%(pr)s::bigint IS NULL OR product_id = %(pr)s)
        GROUP BY 1, 2
        HAVING sum(CASE movement WHEN 'receipt' THEN quantity ELSE -quantity END) <> 0
        ORDER BY 1, 2
        """,
        {"at": at, "wh": warehouse_id, "pr": product_id},
    ).fetchall()


def balance(conn, warehouse_id: int, product_id: int, at: datetime | None = None) -> Decimal:
    rows = balances(conn, at, warehouse_id, product_id)
    return rows[0]["balance"] if rows else Decimal("0")


def turnovers(conn, start: datetime, end: datetime, warehouse_id: int | None = None,
              product_id: int | None = None) -> list[dict]:
    """Остатки и обороты за период [start, end] включительно.

    Для каждой пары (склад, товар): начальный остаток (движения до start),
    приход, расход за период, конечный остаток (движения до end включительно).
    """
    return conn.execute(
        """
        SELECT warehouse_id, product_id,
               coalesce(sum(CASE WHEN period < %(s)s THEN
                   CASE movement WHEN 'receipt' THEN quantity ELSE -quantity END END), 0) AS opening,
               coalesce(sum(CASE WHEN period >= %(s)s AND movement = 'receipt'
                   THEN quantity END), 0) AS receipt,
               coalesce(sum(CASE WHEN period >= %(s)s AND movement = 'expense'
                   THEN quantity END), 0) AS expense,
               sum(CASE movement WHEN 'receipt' THEN quantity ELSE -quantity END) AS closing
        FROM reg_stock_movement
        WHERE period <= %(e)s
          AND (%(wh)s::bigint IS NULL OR warehouse_id = %(wh)s)
          AND (%(pr)s::bigint IS NULL OR product_id = %(pr)s)
        GROUP BY 1, 2
        HAVING sum(CASE movement WHEN 'receipt' THEN quantity ELSE -quantity END) <> 0
            OR count(*) FILTER (WHERE period >= %(s)s) > 0
        ORDER BY 1, 2
        """,
        {"s": start, "e": end, "wh": warehouse_id, "pr": product_id},
    ).fetchall()
