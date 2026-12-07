from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends

from core import catalogs
from core import register as reg

from ..deps import get_conn
from ..schemas import BalanceRow, TurnoverRow

router = APIRouter(prefix="/stock", tags=["Остатки товаров"])


def _named(conn, rows):
    names = catalogs.names(conn)
    for r in rows:
        r["warehouse"] = names["warehouse"][r["warehouse_id"]]
        r["product"] = names["product"][r["product_id"]]
    return sorted(rows, key=lambda r: (r["warehouse"], r["product"]))


@router.get("/balances", response_model=list[BalanceRow])
def balances(on: date | None = None, boundary: Literal["start", "end"] = "end",
             warehouse_id: int | None = None, product_id: int | None = None,
             conn=Depends(get_conn)):
    """Остатки на дату: boundary=end — на конец дня (по умолчанию), start — на начало дня."""
    return _named(conn, reg.balances(conn, on, boundary, warehouse_id, product_id))


@router.get("/turnovers", response_model=list[TurnoverRow])
def turnovers(start: date, end: date, warehouse_id: int | None = None,
              product_id: int | None = None, conn=Depends(get_conn)):
    return _named(conn, reg.turnovers(conn, start, end, warehouse_id, product_id))
