from fastapi import APIRouter, Depends

from core import counterparties as cps

from ..deps import get_conn
from ..schemas import Counterparty, CounterpartyIn

router = APIRouter(prefix="/counterparties", tags=["Контрагенты"])


@router.get("", response_model=list[Counterparty])
def list_counterparties(conn=Depends(get_conn)):
    return cps.list_counterparties(conn)


@router.post("", response_model=Counterparty, status_code=201)
def create_counterparty(body: CounterpartyIn, conn=Depends(get_conn)):
    return cps.get_counterparty(conn, cps.create_counterparty(conn, body.name, body.code,
                                                             body.confirm_duplicate_code))


@router.put("/{counterparty_id}", response_model=Counterparty)
def update_counterparty(counterparty_id: int, body: CounterpartyIn, conn=Depends(get_conn)):
    cps.update_counterparty(conn, counterparty_id, body.name, body.code, body.confirm_duplicate_code)
    return cps.get_counterparty(conn, counterparty_id)
