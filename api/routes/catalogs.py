from fastapi import APIRouter, Depends, Request

from core import catalogs, prices

from ..deps import current_user, get_conn, log_change, need
from ..schemas import Product, ProductIn, Warehouse, WarehouseIn

router = APIRouter(tags=["Справочники"])


@router.get("/products", response_model=list[Product], dependencies=[need("products.view")])
def list_products(conn=Depends(get_conn)):
    return catalogs.list_products(conn)


@router.post("/products", response_model=Product, status_code=201, dependencies=[need("products.edit")])
def create_product(item: ProductIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        product_id = catalogs.create_product(conn, item.code, item.name)
        catalogs.set_product_vat_rate(conn, product_id, item.vat_rate_id)
        log_change(conn, request, user, "product", product_id, None, catalogs.get_item(conn, "product", product_id))
    return catalogs.get_item(conn, "product", product_id)


@router.put("/products/{product_id}", response_model=Product, dependencies=[need("products.edit")])
def update_product(product_id: int, item: ProductIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        before = catalogs.get_item(conn, "product", product_id)
        catalogs.update_product(conn, product_id, item.code, item.name)
        if "vat_rate_id" in item.model_fields_set:
            catalogs.set_product_vat_rate(conn, product_id, item.vat_rate_id)
        log_change(conn, request, user, "product", product_id, before, catalogs.get_item(conn, "product", product_id))
    return catalogs.get_item(conn, "product", product_id)


@router.get("/warehouses", response_model=list[Warehouse], dependencies=[need("warehouses.view")])
def list_warehouses(conn=Depends(get_conn), user=Depends(current_user)):
    """Только склады, к которым у пользователя есть доступ."""
    allowed = user["scope"]["warehouses"]
    return [w for w in catalogs.list_warehouses(conn) if allowed is None or w["id"] in allowed]


@router.post("/warehouses", response_model=Warehouse, status_code=201, dependencies=[need("warehouses.edit")])
def create_warehouse(item: WarehouseIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        wh_id = catalogs.create_warehouse(conn, item.code, item.name)
        prices.set_warehouse_kind(conn, wh_id, item.price_kind_id)
        log_change(conn, request, user, "warehouse", wh_id, None, catalogs.get_item(conn, "warehouse", wh_id))
    return catalogs.get_item(conn, "warehouse", wh_id)


@router.put("/warehouses/{warehouse_id}", response_model=Warehouse, dependencies=[need("warehouses.edit")])
def update_warehouse(warehouse_id: int, item: WarehouseIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        before = catalogs.get_item(conn, "warehouse", warehouse_id)
        catalogs.update_warehouse(conn, warehouse_id, item.code, item.name)
        if "price_kind_id" in item.model_fields_set:
            prices.set_warehouse_kind(conn, warehouse_id, item.price_kind_id)
        log_change(conn, request, user, "warehouse", warehouse_id, before, catalogs.get_item(conn, "warehouse", warehouse_id))
    return catalogs.get_item(conn, "warehouse", warehouse_id)
