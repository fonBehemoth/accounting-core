from fastapi import APIRouter, Depends

from core import catalogs, prices

from ..deps import get_conn
from ..schemas import MarginGroup, MarginGroupIn, Product, ProductIn, Warehouse, WarehouseIn

router = APIRouter(tags=["Справочники"])


@router.get("/products", response_model=list[Product])
def list_products(conn=Depends(get_conn)):
    return catalogs.list_products(conn)


@router.post("/products", response_model=Product, status_code=201)
def create_product(item: ProductIn, conn=Depends(get_conn)):
    with conn.transaction():
        product_id = catalogs.create_product(conn, item.code, item.name)
        catalogs.set_product_vat_rate(conn, product_id, item.vat_rate_id)
        catalogs.set_product_margin_group(conn, product_id, item.margin_group_id)
    return catalogs.get_item(conn, "product", product_id)


@router.put("/products/{product_id}", response_model=Product)
def update_product(product_id: int, item: ProductIn, conn=Depends(get_conn)):
    with conn.transaction():
        catalogs.update_product(conn, product_id, item.code, item.name)
        if "vat_rate_id" in item.model_fields_set:
            catalogs.set_product_vat_rate(conn, product_id, item.vat_rate_id)
        if "margin_group_id" in item.model_fields_set:
            catalogs.set_product_margin_group(conn, product_id, item.margin_group_id)
    return catalogs.get_item(conn, "product", product_id)


@router.get("/warehouses", response_model=list[Warehouse])
def list_warehouses(conn=Depends(get_conn)):
    return catalogs.list_warehouses(conn)


@router.post("/warehouses", response_model=Warehouse, status_code=201)
def create_warehouse(item: WarehouseIn, conn=Depends(get_conn)):
    with conn.transaction():
        wh_id = catalogs.create_warehouse(conn, item.code, item.name)
        prices.set_warehouse_kind(conn, wh_id, item.price_kind_id)
    return catalogs.get_item(conn, "warehouse", wh_id)


@router.put("/warehouses/{warehouse_id}", response_model=Warehouse)
def update_warehouse(warehouse_id: int, item: WarehouseIn, conn=Depends(get_conn)):
    with conn.transaction():
        catalogs.update_warehouse(conn, warehouse_id, item.code, item.name)
        if "price_kind_id" in item.model_fields_set:
            prices.set_warehouse_kind(conn, warehouse_id, item.price_kind_id)
    return catalogs.get_item(conn, "warehouse", warehouse_id)


@router.get("/margin-groups", response_model=list[MarginGroup])
def list_margin_groups(conn=Depends(get_conn)):
    return catalogs.list_margin_groups(conn)


@router.post("/margin-groups", response_model=MarginGroup, status_code=201)
def create_margin_group(item: MarginGroupIn, conn=Depends(get_conn)):
    return catalogs.get_margin_group(conn, catalogs.create_margin_group(conn, item.name))


@router.put("/margin-groups/{group_id}", response_model=MarginGroup)
def update_margin_group(group_id: int, item: MarginGroupIn, conn=Depends(get_conn)):
    catalogs.update_margin_group(conn, group_id, item.name)
    return catalogs.get_margin_group(conn, group_id)
