from fastapi import APIRouter, Depends

from core import vat

from ..deps import get_conn, need
from ..schemas import VatRate, VatRateIn, VatRateUpdate

router = APIRouter(prefix="/vat-rates", tags=["Ставки НДС"])


@router.get("", response_model=list[VatRate], dependencies=[need("vat_rates.view")])
def list_rates(conn=Depends(get_conn)):
    return vat.list_rates(conn)


@router.post("", response_model=VatRate, status_code=201, dependencies=[need("vat_rates.edit")])
def create_rate(body: VatRateIn, conn=Depends(get_conn)):
    return vat.get_rate(conn, vat.create_rate(conn, body.name, body.kind, body.percent,
                                              body.active_from, body.active_to))


@router.put("/{rate_id}", response_model=VatRate, dependencies=[need("vat_rates.edit")])
def update_rate(rate_id: int, body: VatRateUpdate, conn=Depends(get_conn)):
    """Меняются наименование и срок действия; процент — нет (новый процент — новая ставка)."""
    vat.update_rate(conn, rate_id, body.name, body.active_from, body.active_to)
    return vat.get_rate(conn, rate_id)


@router.post("/{rate_id}/default", response_model=VatRate, dependencies=[need("vat_rates.edit")])
def set_default(rate_id: int, conn=Depends(get_conn)):
    vat.set_default(conn, rate_id)
    return vat.get_rate(conn, rate_id)
