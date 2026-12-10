from typing import Literal

from fastapi import APIRouter, Depends, Request

from core import audit, deletion, rights
from core import documents as docs

from ..deps import actor, current_user, get_conn
from ..schemas import DeletionResult, MarkedObject, MarkIn

router = APIRouter(tags=["Пометка на удаление"])

# Путь в API -> вид объекта в ядре.
_KINDS = {"documents": "document", "organizations": "organization", "counterparties": "counterparty",
          "warehouses": "warehouse", "products": "product", "currencies": "currency",
          "vat-rates": "vat_rate", "price-kinds": "price_kind"}


@router.post("/{collection}/{object_id}/mark", status_code=204)
def set_mark(collection: Literal["documents", "organizations", "counterparties", "warehouses", "products",
                                     "currencies", "vat-rates", "price-kinds"],
             object_id: int, body: MarkIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    """Пометить на удаление (mark=true) или снять пометку (mark=false).

    Проведённый документ при пометке распроводится (с проверкой остатков).
    """
    kind = _KINDS[collection]
    if kind == "document":
        doc = docs.get_document(conn, object_id)
        rights.require_scope(conn, user["scope"], doc["organization_id"], doc["warehouse_id"])
    section = doc["doc_type"] if kind == "document" else rights.MARK_SECTIONS[kind]
    rights.require(user["rights"], f"{section}.mark")
    with conn.transaction():
        if kind == "document":
            deletion.set_mark(conn, kind, object_id, body.mark, allow_closed="special.closed_period" in user["rights"])
            audit.document_event(conn, actor(request, user), "doc_marked" if body.mark else "doc_unmarked",
                                 doc, docs.get_document(conn, object_id))
        else:
            deletion.set_mark(conn, kind, object_id, body.mark)
            table, _, field = deletion.CATALOGS[kind]
            row = conn.execute(f"SELECT {field} AS name FROM {table} WHERE id = %s", (object_id,)).fetchone()
            name = row["name"] if row else None
            audit.record(conn, actor(request, user), "catalog_marked" if body.mark else "catalog_unmarked",
                         object_kind=kind, object_id=object_id, object_name=name,
                         organization_id=object_id if kind == "organization" else None)


@router.get("/deletion/marked", response_model=list[MarkedObject])
def list_marked(conn=Depends(get_conn), user=Depends(current_user)):
    """Помеченные на удаление объекты разделов, которые пользователь может смотреть."""
    return [o for o in deletion.list_marked(conn) if _allowed(o, user, "view")]


@router.post("/deletion/delete-marked", response_model=DeletionResult)
def delete_marked(request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    """Удалить помеченные объекты, на которые никто не ссылается. Остальные — с причиной.
    Удаляется только то, на что у пользователя есть право «Удалять помеченные» в его разделе."""
    if not any(r.endswith(".delete") for r in user["rights"]):
        raise rights.RightsError("Нет права удалять помеченные объекты ни в одном разделе. "
                                 "Обратитесь к администратору")
    who = actor(request, user)
    return deletion.delete_marked(
        conn, allowed=lambda o: _allowed(o, user, "delete"),
        allow_closed="special.closed_period" in user["rights"],
        on_deleted=lambda o: audit.record(
            conn, who, "doc_deleted" if o["kind"] == "document" else "catalog_deleted",
            object_kind=o["kind"], object_id=o["id"], object_name=o["name"],
            organization_id=o.get("organization_id") or (o["id"] if o["kind"] == "organization" else None)))


def _allowed(obj: dict, user: dict, action: str) -> bool:
    """Право на раздел объекта и, у документа, доступ к его организации и складу."""
    return (f"{rights.object_section(obj)}.{action}" in user["rights"]
            and (obj["kind"] != "document"
                 or rights.in_scope(user["scope"], obj["organization_id"], obj["warehouse_id"])))
