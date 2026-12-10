from datetime import date

from fastapi import APIRouter, Depends, Request

from core import prices

from ..deps import current_user, get_conn, log_change, need
from ..schemas import PriceHistoryRow, PriceIn, PriceKind, PriceKindIn, PriceRow, SalePrice

router = APIRouter(tags=["Цены"])


@router.get("/price-kinds", response_model=list[PriceKind], dependencies=[need("prices.view")])
def list_kinds(conn=Depends(get_conn)):
    return prices.list_kinds(conn)


@router.post("/price-kinds", response_model=PriceKind, status_code=201, dependencies=[need("prices.edit")])
def create_kind(body: PriceKindIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        kid = prices.create_kind(conn, body.name, body.includes_vat)
        log_change(conn, request, user, "price_kind", kid, None, prices.get_kind(conn, kid))
    return prices.get_kind(conn, kid)


@router.put("/price-kinds/{kind_id}", response_model=PriceKind, dependencies=[need("prices.edit")])
def update_kind(kind_id: int, body: PriceKindIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        before = prices.get_kind(conn, kind_id)
        prices.update_kind(conn, kind_id, body.name, body.includes_vat)
        log_change(conn, request, user, "price_kind", kind_id, before, prices.get_kind(conn, kind_id))
    return prices.get_kind(conn, kind_id)


@router.post("/price-kinds/{kind_id}/default", response_model=PriceKind, dependencies=[need("prices.edit")])
def set_default(kind_id: int, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        before = prices.get_kind(conn, kind_id)
        prices.set_default_kind(conn, kind_id)
        log_change(conn, request, user, "price_kind", kind_id, before, prices.get_kind(conn, kind_id))
    return prices.get_kind(conn, kind_id)


@router.get("/prices", response_model=list[PriceRow], dependencies=[need("prices.view")])
def price_list(price_kind_id: int, on: date, conn=Depends(get_conn)):
    """Действующие на дату цены вида цен."""
    return prices.price_list(conn, price_kind_id, on)


@router.post("/prices", status_code=204, dependencies=[need("prices.edit")])
def set_price(body: PriceIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    """Ввести или исправить цену товара на дату."""
    with conn.transaction():
        old = _price_on(conn, body.price_kind_id, body.product_id, body.price_date)
        prices.set_price(conn, body.price_kind_id, body.product_id, body.price_date, body.price)
        log_change(conn, request, user, "price", body.product_id, {"price": old} if old is not None else {},
                   {"price": body.price}, event="price_set", name=_price_name(conn, body.price_kind_id, body.product_id),
                   details={"price_kind_id": body.price_kind_id, "price_date": body.price_date})


@router.delete("/prices/{price_kind_id}/{product_id}/{price_date}", status_code=204, dependencies=[need("prices.edit")])
def delete_price(price_kind_id: int, product_id: int, price_date: date, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        old = _price_on(conn, price_kind_id, product_id, price_date)
        prices.delete_price(conn, price_kind_id, product_id, price_date)
        log_change(conn, request, user, "price", product_id, {"price": old}, {"price": None}, event="price_deleted",
                   name=_price_name(conn, price_kind_id, product_id),
                   details={"price_kind_id": price_kind_id, "price_date": price_date})


def _price_on(conn, kind_id, product_id, on):
    """Цена, введённая именно на эту дату (None — не было)."""
    row = conn.execute("SELECT price FROM product_price WHERE price_kind_id = %s AND product_id = %s "
                       "AND price_date = %s", (kind_id, product_id, on)).fetchone()
    return row["price"] if row else None


def _price_name(conn, kind_id, product_id):
    row = conn.execute("SELECT k.name AS kind, p.name AS product FROM catalog_price_kind k, catalog_product p "
                       "WHERE k.id = %s AND p.id = %s", (kind_id, product_id)).fetchone()
    return f"{row['product']} — {row['kind']}" if row else None


@router.get("/prices/history", response_model=list[PriceHistoryRow], dependencies=[need("prices.view")])
def history(price_kind_id: int, product_id: int, conn=Depends(get_conn)):
    return prices.price_history(conn, price_kind_id, product_id)


@router.get("/prices/sale-price", response_model=SalePrice | None, dependencies=[need("prices.view")])
def sale_price(warehouse_id: int, product_id: int, on: date, prices_include_vat: bool | None = None,
               conn=Depends(get_conn)):
    """Цена продажи со склада на дату (для подстановки в документ); null — цены нет."""
    return prices.sale_price(conn, warehouse_id, product_id, on, prices_include_vat)
