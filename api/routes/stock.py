from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends

from core import catalogs
from core import organizations as orgs
from core import register as reg

from core import rights

from ..deps import current_user, get_conn
from ..schemas import BalanceRow, RetailRow, TurnoverRow

router = APIRouter(prefix="/stock", tags=["Остатки товаров"])

_TURNOVER_SUMS = ("opening_amount", "receipt_amount", "expense_amount", "closing_amount")


def _scoped(rows, user):
    return [r for r in rows if rights.in_scope(user["scope"], r["organization_id"], r["warehouse_id"])]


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
             organization_id: int | None = None, conn=Depends(get_conn), user=Depends(current_user)):
    """Остатки на дату: boundary=end — на конец дня (по умолчанию), start — на начало дня.
    Стоимость остатка — себестоимость: без права её видеть поле пустое."""
    rights.require(user["rights"], "stock.view")
    return rights.hide_stock(_named(conn, _scoped(reg.balances(conn, on, boundary, warehouse_id, product_id, organization_id), user)),
                             user["rights"], ("amount",))


@router.get("/turnovers", response_model=list[TurnoverRow])
def turnovers(start: date, end: date, warehouse_id: int | None = None,
              product_id: int | None = None, organization_id: int | None = None,
              conn=Depends(get_conn), user=Depends(current_user)):
    rights.require(user["rights"], "stock.view")
    return rights.hide_stock(_named(conn, _scoped(reg.turnovers(conn, start, end, warehouse_id, product_id, organization_id), user)),
                             user["rights"], _TURNOVER_SUMS)


@router.get("/retail", response_model=list[RetailRow])
def retail_balances(on: date | None = None, organization_id: int | None = None,
                    warehouse_id: int | None = None, conn=Depends(get_conn), user=Depends(current_user)):
    """Метод «по цене продажи»: по складам и товарам — продажная стоимость, НДС, торговая наценка, себестоимость.
    Только с правом видеть себестоимость и наценку."""
    rights.require(user["rights"], "stock.view")
    rights.require(user["rights"], "special.see_cost")
    names = catalogs.names(conn)
    org_names = {o["id"]: o["name"] for o in orgs.list_organizations(conn)}
    rows = _scoped(reg.retail_balances(conn, on, organization_id, warehouse_id), user)
    for r in rows:
        r["organization"] = org_names[r["organization_id"]]
        r["warehouse"] = names["warehouse"][r["warehouse_id"]]
        r["product"] = names["product"][r["product_id"]]
    return rows
