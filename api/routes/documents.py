from datetime import date

from fastapi import APIRouter, Depends

from core import catalogs
from core import documents as docs
from core import counterparties as cps
from core import organizations as orgs

from ..deps import get_conn
from ..schemas import Document, DocumentIn, DocumentListItem, DocumentUpdate, MoveIn

router = APIRouter(prefix="/documents", tags=["Документы"])


def _lines(lines):
    return [docs.Line(ln.product_id, ln.quantity) for ln in lines]


def _full(conn, doc_id: int) -> dict:
    doc = docs.get_document(conn, doc_id)
    names = catalogs.names(conn)
    doc["warehouse"] = names["warehouse"][doc["warehouse_id"]]
    doc["organization"] = orgs.get_organization(conn, doc["organization_id"])["name"]
    doc["counterparty"] = (cps.get_counterparty(conn, doc["counterparty_id"])["name"]
                           if doc["counterparty_id"] else None)
    for ln in doc["lines"]:
        ln["product"] = names["product"][ln["product_id"]]
    return doc


@router.get("", response_model=list[DocumentListItem])
def list_documents(start: date, end: date, doc_type: str | None = None, conn=Depends(get_conn)):
    return docs.list_documents(conn, start, end, doc_type)


@router.post("", response_model=Document, status_code=201)
def create_document(body: DocumentIn, conn=Depends(get_conn)):
    doc_id = docs.create_document(conn, body.doc_type, None, body.doc_date,
                                  body.warehouse_id, _lines(body.lines), post=body.post,
                                  organization_id=body.organization_id,
                                  counterparty_id=body.counterparty_id)
    return _full(conn, doc_id)


@router.get("/{doc_id}", response_model=Document)
def get_document(doc_id: int, conn=Depends(get_conn)):
    return _full(conn, doc_id)


@router.put("/{doc_id}", response_model=Document)
def update_document(doc_id: int, body: DocumentUpdate, conn=Depends(get_conn)):
    extra = {"counterparty_id": body.counterparty_id} if "counterparty_id" in body.model_fields_set else {}
    docs.update_document(conn, doc_id, doc_date=body.doc_date, warehouse_id=body.warehouse_id,
                         lines=None if body.lines is None else _lines(body.lines), **extra)
    return _full(conn, doc_id)


@router.post("/{doc_id}/post", response_model=Document)
def post_document(doc_id: int, conn=Depends(get_conn)):
    docs.post(conn, doc_id)
    return _full(conn, doc_id)


@router.post("/{doc_id}/unpost", response_model=Document)
def unpost_document(doc_id: int, conn=Depends(get_conn)):
    docs.unpost(conn, doc_id)
    return _full(conn, doc_id)


@router.post("/{doc_id}/move", response_model=Document)
def move_document(doc_id: int, body: MoveIn, conn=Depends(get_conn)):
    docs.move_in_day(conn, doc_id, body.position)
    return _full(conn, doc_id)
