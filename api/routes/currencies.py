from datetime import date

from fastapi import APIRouter, Depends, Request

from core import currencies as cur

from ..deps import current_user, get_conn, log_change, need
from ..schemas import Currency, CurrencyIn, CurrencyUpdate, Rate, RateIn

router = APIRouter(prefix="/currencies", tags=["Валюты"])


@router.get("", response_model=list[Currency], dependencies=[need("currencies.view")])
def list_currencies(conn=Depends(get_conn)):
    """Валюты: первой — основная валюта учёта, с последним курсом."""
    return cur.list_currencies(conn)


@router.post("", response_model=Currency, status_code=201, dependencies=[need("currencies.edit")])
def create_currency(body: CurrencyIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        cid = cur.create_currency(conn, body.code, body.name, body.decimals)
        log_change(conn, request, user, "currency", cid, None, cur.get_currency(conn, cid))
    return cur.get_currency(conn, cid)


@router.put("/{currency_id}", response_model=Currency, dependencies=[need("currencies.edit")])
def update_currency(currency_id: int, body: CurrencyUpdate, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        before = cur.get_currency(conn, currency_id)
        cur.update_currency(conn, currency_id, body.name)
        log_change(conn, request, user, "currency", currency_id, before, cur.get_currency(conn, currency_id))
    return cur.get_currency(conn, currency_id)


@router.get("/{currency_id}/rates", response_model=list[Rate], dependencies=[need("currencies.view")])
def list_rates(currency_id: int, start: date | None = None, end: date | None = None, conn=Depends(get_conn)):
    return cur.list_rates(conn, currency_id, start, end)


@router.post("/{currency_id}/rates", response_model=list[Rate], dependencies=[need("currencies.edit")])
def set_rate(currency_id: int, body: RateIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    """Ввести или исправить курс на дату. Возвращает все курсы валюты."""
    with conn.transaction():
        old = next((r for r in cur.list_rates(conn, currency_id, body.rate_date, body.rate_date)), None)
        cur.set_rate(conn, currency_id, body.rate_date, body.rate, body.multiplicity)
        new = next(r for r in cur.list_rates(conn, currency_id, body.rate_date, body.rate_date))
        log_change(conn, request, user, "currency", currency_id, old or {}, new, event="rate_set",
                   name=cur.get_currency(conn, currency_id)["code"], details={"rate_date": body.rate_date})
    return cur.list_rates(conn, currency_id)


@router.delete("/{currency_id}/rates/{rate_date}", status_code=204, dependencies=[need("currencies.edit")])
def delete_rate(currency_id: int, rate_date: date, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        old = next((r for r in cur.list_rates(conn, currency_id, rate_date, rate_date)), None)
        cur.delete_rate(conn, currency_id, rate_date)
        log_change(conn, request, user, "currency", currency_id, old, {}, event="rate_deleted",
                   name=cur.get_currency(conn, currency_id)["code"], details={"rate_date": rate_date})
