from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends

from core import catalogs
from core import organizations as orgs
from core import register as reg

from ..deps import get_conn
from ..schemas import BalanceRow, RetailRow, TurnoverRow

router = APIRouter(prefix="/stock", tags=["Остатки товаров"])


def _named(conn, rows):
    names = catalogs.names(conn)
    org_names = {o["id"]: o["name"] for o in orgs.list_organizations(conn)}
    for r in rows:
        r["organization"] = org_names[r["organization_id"]]
        r["warehouse"] = names["warehouse"][r["warehouse_id"]]
        r["product"] = names["product"][r["product_id"]]
    return sorted(rows, key=lambda r: (r["organization"], r["warehouse"], r["product"]))


@router.get("/balances", response_model=list[BalanceRow])
def balances(on: date | None = None, boundary: Literal["start", "end"] = "end",
             warehouse_id: int | None = None, product_id: int | None = None,
             organization_id: int | None = None, conn=Depends(get_conn)):
    """Остатки на дату: boundary=end — на конец дня (по умолчанию), start — на начало дня."""
    return _named(conn, reg.balances(conn, on, boundary, warehouse_id, product_id, organization_id))


@router.get("/turnovers", response_model=list[TurnoverRow])
def turnovers(start: date, end: date, warehouse_id: int | None = None,
              product_id: int | None = None, organization_id: int | None = None,
              conn=Depends(get_conn)):
    return _named(conn, reg.turnovers(conn, start, end, warehouse_id, product_id, organization_id))


@router.get("/retail", response_model=list[RetailRow])
def retail_balances(on: date | None = None, organization_id: int | None = None,
                    warehouse_id: int | None = None, conn=Depends(get_conn)):
    """Метод «по цене продажи»: по складам — продажная стоимость, НДС, торговая наценка, себестоимость."""
    names = catalogs.names(conn)
    org_names = {o["id"]: o["name"] for o in orgs.list_organizations(conn)}
    rows = reg.retail_balances(conn, on, organization_id, warehouse_id)
    groups = {g["id"]: g["name"] for g in catalogs.list_margin_groups(conn)}
    for r in rows:
        r["margin_group"] = groups.get(r["margin_group_id"], "Без группы")
        r["organization"] = org_names[r["organization_id"]]
        r["warehouse"] = names["warehouse"][r["warehouse_id"]]
    return rows
