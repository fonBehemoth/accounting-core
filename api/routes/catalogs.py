from fastapi import APIRouter, Depends

from core import catalogs

from ..deps import get_conn
from ..schemas import CatalogItem, CatalogItemIn, Product, ProductIn

router = APIRouter(tags=["Справочники"])


@router.get("/products", response_model=list[Product])
def list_products(conn=Depends(get_conn)):
    return catalogs.list_products(conn)


@router.post("/products", response_model=Product, status_code=201)
def create_product(item: ProductIn, conn=Depends(get_conn)):
    with conn.transaction():
        product_id = catalogs.create_product(conn, item.code, item.name)
        catalogs.set_product_vat_rate(conn, product_id, item.vat_rate_id)
    return catalogs.get_item(conn, "product", product_id)


@router.put("/products/{product_id}", response_model=Product)
def update_product(product_id: int, item: ProductIn, conn=Depends(get_conn)):
    with conn.transaction():
        catalogs.update_product(conn, product_id, item.code, item.name)
        if "vat_rate_id" in item.model_fields_set:
            catalogs.set_product_vat_rate(conn, product_id, item.vat_rate_id)
    return catalogs.get_item(conn, "product", product_id)


@router.get("/warehouses", response_model=list[CatalogItem])
def list_warehouses(conn=Depends(get_conn)):
    return catalogs.list_warehouses(conn)


@router.post("/warehouses", response_model=CatalogItem, status_code=201)
def create_warehouse(item: CatalogItemIn, conn=Depends(get_conn)):
    return catalogs.get_item(conn, "warehouse", catalogs.create_warehouse(conn, item.code, item.name))


@router.put("/warehouses/{warehouse_id}", response_model=CatalogItem)
def update_warehouse(warehouse_id: int, item: CatalogItemIn, conn=Depends(get_conn)):
    catalogs.update_warehouse(conn, warehouse_id, item.code, item.name)
    return catalogs.get_item(conn, "warehouse", warehouse_id)
