from fastapi import APIRouter, Depends, Request

from core import counterparties as cps
from core import countries

from ..deps import current_user, get_conn, log_change, need
from ..schemas import Counterparty, CounterpartyIn, Country

router = APIRouter(prefix="/counterparties", tags=["Контрагенты"])


@router.get("", response_model=list[Counterparty], dependencies=[need("counterparties.view")])
def list_counterparties(conn=Depends(get_conn)):
    return cps.list_counterparties(conn)


@router.get("/countries", response_model=list[Country], dependencies=[need("counterparties.view")])
def list_countries():
    """Страны регистрации контрагентов."""
    return [{"code": c, "name": n} for c, n in countries.COUNTRIES.items()]


@router.post("", response_model=Counterparty, status_code=201, dependencies=[need("counterparties.edit")])
def create_counterparty(body: CounterpartyIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        cp_id = cps.create_counterparty(conn, body.name, body.code, body.confirm_duplicate, body.country)
        if body.prices_include_vat is not None:
            cps.set_prices_include_vat(conn, cp_id, body.prices_include_vat)
        log_change(conn, request, user, "counterparty", cp_id, None, cps.get_counterparty(conn, cp_id))
    return cps.get_counterparty(conn, cp_id)


@router.put("/{counterparty_id}", response_model=Counterparty, dependencies=[need("counterparties.edit")])
def update_counterparty(counterparty_id: int, body: CounterpartyIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        before = cps.get_counterparty(conn, counterparty_id)
        cps.update_counterparty(conn, counterparty_id, body.name, body.code, body.confirm_duplicate,
                                body.country)
        if body.prices_include_vat is not None:
            cps.set_prices_include_vat(conn, counterparty_id, body.prices_include_vat)
        log_change(conn, request, user, "counterparty", counterparty_id, before, cps.get_counterparty(conn, counterparty_id))
    return cps.get_counterparty(conn, counterparty_id)
