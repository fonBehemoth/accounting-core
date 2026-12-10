from typing import Literal

from fastapi import APIRouter, Depends

from core import deletion, rights
from core import documents as docs

from ..deps import current_user, get_conn
from ..schemas import DeletionResult, MarkedObject, MarkIn

router = APIRouter(tags=["Пометка на удаление"])

# Путь в API -> вид объекта в ядре.
_KINDS = {"documents": "document", "organizations": "organization", "counterparties": "counterparty",
          "warehouses": "warehouse", "products": "product", "currencies": "currency",
          "vat-rates": "vat_rate", "price-kinds": "price_kind"}


@router.post("/{collection}/{object_id}/mark", status_code=204)
def set_mark(collection: Literal["documents", "organizations", "counterparties", "warehouses", "products",
                                     "currencies", "vat-rates", "price-kinds"],
             object_id: int, body: MarkIn, conn=Depends(get_conn), user=Depends(current_user)):
    """Пометить на удаление (mark=true) или снять пометку (mark=false).

    Проведённый документ при пометке распроводится (с проверкой остатков).
    """
    kind = _KINDS[collection]
    section = docs.get_document(conn, object_id)["doc_type"] if kind == "document" else rights.MARK_SECTIONS[kind]
    rights.require(user["rights"], f"{section}.mark")
    deletion.set_mark(conn, kind, object_id, body.mark)


@router.get("/deletion/marked", response_model=list[MarkedObject])
def list_marked(conn=Depends(get_conn), user=Depends(current_user)):
    """Помеченные на удаление объекты разделов, которые пользователь может смотреть."""
    return [o for o in deletion.list_marked(conn) if f"{rights.object_section(o)}.view" in user["rights"]]


@router.post("/deletion/delete-marked", response_model=DeletionResult)
def delete_marked(conn=Depends(get_conn), user=Depends(current_user)):
    """Удалить помеченные объекты, на которые никто не ссылается. Остальные — с причиной.
    Удаляется только то, на что у пользователя есть право «Удалять помеченные» в его разделе."""
    if not any(r.endswith(".delete") for r in user["rights"]):
        raise rights.RightsError("Нет права удалять помеченные объекты ни в одном разделе. "
                                 "Обратитесь к администратору")
    return deletion.delete_marked(
        conn, allowed=lambda o: f"{rights.object_section(o)}.delete" in user["rights"])
