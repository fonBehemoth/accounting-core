from datetime import date

from fastapi import APIRouter, Depends

from core import prices

from ..deps import get_conn, need
from ..schemas import PriceHistoryRow, PriceIn, PriceKind, PriceKindIn, PriceRow, SalePrice

router = APIRouter(tags=["Цены"])


@router.get("/price-kinds", response_model=list[PriceKind], dependencies=[need("prices.view")])
def list_kinds(conn=Depends(get_conn)):
    return prices.list_kinds(conn)


@router.post("/price-kinds", response_model=PriceKind, status_code=201, dependencies=[need("prices.edit")])
def create_kind(body: PriceKindIn, conn=Depends(get_conn)):
    return prices.get_kind(conn, prices.create_kind(conn, body.name, body.includes_vat))


@router.put("/price-kinds/{kind_id}", response_model=PriceKind, dependencies=[need("prices.edit")])
def update_kind(kind_id: int, body: PriceKindIn, conn=Depends(get_conn)):
    prices.update_kind(conn, kind_id, body.name, body.includes_vat)
    return prices.get_kind(conn, kind_id)


@router.post("/price-kinds/{kind_id}/default", response_model=PriceKind, dependencies=[need("prices.edit")])
def set_default(kind_id: int, conn=Depends(get_conn)):
    prices.set_default_kind(conn, kind_id)
    return prices.get_kind(conn, kind_id)


@router.get("/prices", response_model=list[PriceRow], dependencies=[need("prices.view")])
def price_list(price_kind_id: int, on: date, conn=Depends(get_conn)):
    """Действующие на дату цены вида цен."""
    return prices.price_list(conn, price_kind_id, on)


@router.post("/prices", status_code=204, dependencies=[need("prices.edit")])
def set_price(body: PriceIn, conn=Depends(get_conn)):
    """Ввести или исправить цену товара на дату."""
    prices.set_price(conn, body.price_kind_id, body.product_id, body.price_date, body.price)


@router.delete("/prices/{price_kind_id}/{product_id}/{price_date}", status_code=204, dependencies=[need("prices.edit")])
def delete_price(price_kind_id: int, product_id: int, price_date: date, conn=Depends(get_conn)):
    prices.delete_price(conn, price_kind_id, product_id, price_date)


@router.get("/prices/history", response_model=list[PriceHistoryRow], dependencies=[need("prices.view")])
def history(price_kind_id: int, product_id: int, conn=Depends(get_conn)):
    return prices.price_history(conn, price_kind_id, product_id)


@router.get("/prices/sale-price", response_model=SalePrice | None, dependencies=[need("prices.view")])
def sale_price(warehouse_id: int, product_id: int, on: date, prices_include_vat: bool | None = None,
               conn=Depends(get_conn)):
    """Цена продажи со склада на дату (для подстановки в документ); null — цены нет."""
    return prices.sale_price(conn, warehouse_id, product_id, on, prices_include_vat)
