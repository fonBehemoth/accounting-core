from fastapi import APIRouter, Depends

from core import catalogs

from ..deps import get_conn
from ..schemas import CatalogItem, CatalogItemIn

router = APIRouter(tags=["Справочники"])


@router.get("/products", response_model=list[CatalogItem])
def list_products(conn=Depends(get_conn)):
    return catalogs.list_products(conn)


@router.post("/products", response_model=CatalogItem, status_code=201)
def create_product(item: CatalogItemIn, conn=Depends(get_conn)):
    new_id = catalogs.create_product(conn, item.code, item.name)
    return {"id": new_id, "code": item.code.strip(), "name": item.name.strip()}


@router.put("/products/{product_id}", response_model=CatalogItem)
def update_product(product_id: int, item: CatalogItemIn, conn=Depends(get_conn)):
    catalogs.update_product(conn, product_id, item.code, item.name)
    return {"id": product_id, "code": item.code.strip(), "name": item.name.strip()}


@router.get("/warehouses", response_model=list[CatalogItem])
def list_warehouses(conn=Depends(get_conn)):
    return catalogs.list_warehouses(conn)


@router.post("/warehouses", response_model=CatalogItem, status_code=201)
def create_warehouse(item: CatalogItemIn, conn=Depends(get_conn)):
    new_id = catalogs.create_warehouse(conn, item.code, item.name)
    return {"id": new_id, "code": item.code.strip(), "name": item.name.strip()}


@router.put("/warehouses/{warehouse_id}", response_model=CatalogItem)
def update_warehouse(warehouse_id: int, item: CatalogItemIn, conn=Depends(get_conn)):
    catalogs.update_warehouse(conn, warehouse_id, item.code, item.name)
    return {"id": warehouse_id, "code": item.code.strip(), "name": item.name.strip()}
