from datetime import date

from fastapi import APIRouter, Depends

from core import currencies as cur

from ..deps import get_conn, need
from ..schemas import Currency, CurrencyIn, CurrencyUpdate, Rate, RateIn

router = APIRouter(prefix="/currencies", tags=["Валюты"])


@router.get("", response_model=list[Currency], dependencies=[need("currencies.view")])
def list_currencies(conn=Depends(get_conn)):
    """Валюты: первой — основная валюта учёта, с последним курсом."""
    return cur.list_currencies(conn)


@router.post("", response_model=Currency, status_code=201, dependencies=[need("currencies.edit")])
def create_currency(body: CurrencyIn, conn=Depends(get_conn)):
    return cur.get_currency(conn, cur.create_currency(conn, body.code, body.name, body.decimals))


@router.put("/{currency_id}", response_model=Currency, dependencies=[need("currencies.edit")])
def update_currency(currency_id: int, body: CurrencyUpdate, conn=Depends(get_conn)):
    cur.update_currency(conn, currency_id, body.name)
    return cur.get_currency(conn, currency_id)


@router.get("/{currency_id}/rates", response_model=list[Rate], dependencies=[need("currencies.view")])
def list_rates(currency_id: int, start: date | None = None, end: date | None = None, conn=Depends(get_conn)):
    return cur.list_rates(conn, currency_id, start, end)


@router.post("/{currency_id}/rates", response_model=list[Rate], dependencies=[need("currencies.edit")])
def set_rate(currency_id: int, body: RateIn, conn=Depends(get_conn)):
    """Ввести или исправить курс на дату. Возвращает все курсы валюты."""
    cur.set_rate(conn, currency_id, body.rate_date, body.rate, body.multiplicity)
    return cur.list_rates(conn, currency_id)


@router.delete("/{currency_id}/rates/{rate_date}", status_code=204, dependencies=[need("currencies.edit")])
def delete_rate(currency_id: int, rate_date: date, conn=Depends(get_conn)):
    cur.delete_rate(conn, currency_id, rate_date)
