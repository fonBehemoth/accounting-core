from fastapi import APIRouter, Depends, Request

from core import vat

from ..deps import current_user, get_conn, log_change, need
from ..schemas import VatRate, VatRateIn, VatRateUpdate

router = APIRouter(prefix="/vat-rates", tags=["Ставки НДС"])


@router.get("", response_model=list[VatRate], dependencies=[need("vat_rates.view")])
def list_rates(conn=Depends(get_conn)):
    return vat.list_rates(conn)


@router.post("", response_model=VatRate, status_code=201, dependencies=[need("vat_rates.edit")])
def create_rate(body: VatRateIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        rid = vat.create_rate(conn, body.name, body.kind, body.percent, body.active_from, body.active_to)
        log_change(conn, request, user, "vat_rate", rid, None, vat.get_rate(conn, rid))
    return vat.get_rate(conn, rid)


@router.put("/{rate_id}", response_model=VatRate, dependencies=[need("vat_rates.edit")])
def update_rate(rate_id: int, body: VatRateUpdate, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    """Меняются наименование и срок действия; процент — нет (новый процент — новая ставка)."""
    with conn.transaction():
        before = vat.get_rate(conn, rate_id)
        vat.update_rate(conn, rate_id, body.name, body.active_from, body.active_to)
        log_change(conn, request, user, "vat_rate", rate_id, before, vat.get_rate(conn, rate_id))
    return vat.get_rate(conn, rate_id)


@router.post("/{rate_id}/default", response_model=VatRate, dependencies=[need("vat_rates.edit")])
def set_default(rate_id: int, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        before = vat.get_rate(conn, rate_id)
        vat.set_default(conn, rate_id)
        log_change(conn, request, user, "vat_rate", rate_id, before, vat.get_rate(conn, rate_id))
    return vat.get_rate(conn, rate_id)
