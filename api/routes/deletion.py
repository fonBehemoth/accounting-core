from typing import Literal

from fastapi import APIRouter, Depends

from core import deletion

from ..deps import get_conn
from ..schemas import DeletionResult, MarkedObject, MarkIn

router = APIRouter(tags=["Пометка на удаление"])

# Путь в API -> вид объекта в ядре.
_KINDS = {"documents": "document", "organizations": "organization", "counterparties": "counterparty",
          "warehouses": "warehouse", "products": "product", "currencies": "currency",
          "vat-rates": "vat_rate", "price-kinds": "price_kind",
          "margin-groups": "margin_group"}


@router.post("/{collection}/{object_id}/mark", status_code=204)
def set_mark(collection: Literal["documents", "organizations", "counterparties", "warehouses", "products",
                                     "currencies", "vat-rates", "price-kinds", "margin-groups"],
             object_id: int, body: MarkIn, conn=Depends(get_conn)):
    """Пометить на удаление (mark=true) или снять пометку (mark=false).

    Проведённый документ при пометке распроводится (с проверкой остатков).
    """
    deletion.set_mark(conn, _KINDS[collection], object_id, body.mark)


@router.get("/deletion/marked", response_model=list[MarkedObject])
def list_marked(conn=Depends(get_conn)):
    """Все помеченные на удаление объекты."""
    return deletion.list_marked(conn)


@router.post("/deletion/delete-marked", response_model=DeletionResult)
def delete_marked(conn=Depends(get_conn)):
    """Удалить помеченные объекты, на которые никто не ссылается. Остальные — с причиной."""
    return deletion.delete_marked(conn)
