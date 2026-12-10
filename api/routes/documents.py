from datetime import date

from fastapi import APIRouter, Depends, Request

from core import catalogs, currencies, vat
from core import documents as docs
from core import counterparties as cps
from core import organizations as orgs
from core import retail

from core import audit, rights

from ..deps import actor, current_user, get_conn
from ..schemas import Document, DocumentIn, DocumentListItem, DocumentUpdate, MoveIn, RevaluationLine

router = APIRouter(prefix="/documents", tags=["Документы"])


def _lines(lines):
    return [docs.Line(ln.product_id, ln.quantity, ln.price, ln.vat_rate_id, ln.old_price) for ln in lines]


def _full(conn, doc_id: int, user: dict) -> dict:
    return rights.hide_document(_names(conn, docs.get_document(conn, doc_id)), user["rights"])


def _closed(user: dict) -> bool:
    return "special.closed_period" in user["rights"]


def _doc_type(conn, doc_id: int, user: dict | None = None) -> str:
    """Вид документа; с user — заодно проверка доступа к его организации и складу."""
    doc = docs.get_document(conn, doc_id)
    if user is not None:
        rights.require_scope(conn, user["scope"], doc["organization_id"], doc["warehouse_id"])
    return doc["doc_type"]


def _names(conn, doc: dict) -> dict:
    names = catalogs.names(conn)
    rates = {r["id"]: r["name"] for r in vat.list_rates(conn)}
    doc["currency"] = currencies.get_currency(conn, doc["currency_id"])["code"]
    doc["warehouse"] = names["warehouse"][doc["warehouse_id"]]
    doc["organization"] = orgs.get_organization(conn, doc["organization_id"])["name"]
    doc["counterparty"] = (cps.get_counterparty(conn, doc["counterparty_id"])["name"]
                           if doc["counterparty_id"] else None)
    for ln in doc["lines"]:
        ln["product"] = names["product"][ln["product_id"]]
        ln["vat_rate"] = rates.get(ln["vat_rate_id"])
    return doc


@router.get("/revaluation-lines", response_model=list[RevaluationLine])
def revaluation_lines(organization_id: int, warehouse_id: int, on: date, conn=Depends(get_conn),
                      user=Depends(current_user)):
    """Строки переоценки по изменению цен продажи склада на дату (остаток на начало дня)."""
    rights.require_doc_edit(user["rights"], "revaluation")
    rights.require_scope(conn, user["scope"], organization_id, warehouse_id)
    names = catalogs.names(conn)
    rows = retail.revaluation_lines(conn, organization_id, warehouse_id, on)
    for r in rows:
        r["product"] = names["product"][r["product_id"]]
    return rows


@router.get("", response_model=list[DocumentListItem])
def list_documents(start: date, end: date, doc_type: str | None = None, conn=Depends(get_conn),
                   user=Depends(current_user)):
    """Только виды документов, которые пользователь может смотреть; суммы — по праву их видеть."""
    rows = [d for d in docs.list_documents(conn, start, end, doc_type)
            if f"{d['doc_type']}.view" in user["rights"]
            and rights.in_scope(user["scope"], d["organization_id"], d["warehouse_id"])]
    return [rights.hide_document(d, user["rights"]) for d in rows]


@router.post("", response_model=Document, status_code=201)
def create_document(body: DocumentIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    rights.require_doc_edit(user["rights"], body.doc_type)
    rights.require_scope(conn, user["scope"], body.organization_id, body.warehouse_id)
    if body.post:
        rights.require(user["rights"], f"{body.doc_type}.post")
    with conn.transaction():
        doc_id = docs.create_document(conn, body.doc_type, None, body.doc_date,
                                    body.warehouse_id, _lines(body.lines), post=body.post,
                                    organization_id=body.organization_id,
                                    counterparty_id=body.counterparty_id, currency_id=body.currency_id,
                                    prices_include_vat=body.prices_include_vat,
                                    supplier_doc_number=body.supplier_doc_number,
                                    supplier_doc_date=body.supplier_doc_date,
                                    confirm_duplicate=body.confirm_duplicate, allow_closed=_closed(user))
        after = docs.get_document(conn, doc_id)
        audit.document_event(conn, actor(request, user), "doc_created", None, after)
        if after["posted"]:
            audit.document_event(conn, actor(request, user), "doc_posted", None, after)
    return _full(conn, doc_id, user)


@router.post("/calculate", response_model=Document)
def calculate_document(body: DocumentIn, conn=Depends(get_conn), user=Depends(current_user)):
    """Суммы и НДС без записи документа — для показа итогов в форме."""
    rights.require_doc_edit(user["rights"], body.doc_type)
    rights.require_scope(conn, user["scope"], body.organization_id, body.warehouse_id)
    return rights.hide_document(_names(conn, docs.preview(conn, body.doc_type, body.doc_date, body.warehouse_id, _lines(body.lines),
                                     organization_id=body.organization_id, counterparty_id=body.counterparty_id,
                                     currency_id=body.currency_id, prices_include_vat=body.prices_include_vat)), user["rights"])


@router.get("/{doc_id}", response_model=Document)
def get_document(doc_id: int, conn=Depends(get_conn), user=Depends(current_user)):
    rights.require(user["rights"], f"{_doc_type(conn, doc_id, user)}.view")
    return _full(conn, doc_id, user)


@router.put("/{doc_id}", response_model=Document)
def update_document(doc_id: int, body: DocumentUpdate, request: Request, conn=Depends(get_conn),
                    user=Depends(current_user)):
    doc_type = _doc_type(conn, doc_id, user)
    rights.require_doc_edit(user["rights"], doc_type)
    rights.require_scope(conn, user["scope"], warehouse_id=body.warehouse_id)
    if docs.get_document(conn, doc_id)["posted"]:  # запись проведённого — перепроведение
        rights.require(user["rights"], f"{doc_type}.post")
    extra = {f: getattr(body, f) for f in ("counterparty_id", "currency_id", "prices_include_vat",
                                           "supplier_doc_number", "supplier_doc_date")
             if f in body.model_fields_set}
    with conn.transaction():
        before = docs.get_document(conn, doc_id)
        docs.update_document(conn, doc_id, doc_date=body.doc_date, warehouse_id=body.warehouse_id,
                             lines=None if body.lines is None else _lines(body.lines),
                             confirm_duplicate=body.confirm_duplicate, allow_closed=_closed(user), **extra)
        audit.document_event(conn, actor(request, user), "doc_changed", before, docs.get_document(conn, doc_id))
    return _full(conn, doc_id, user)


@router.post("/{doc_id}/post", response_model=Document)
def post_document(doc_id: int, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    rights.require(user["rights"], f"{_doc_type(conn, doc_id, user)}.post")
    with conn.transaction():
        before = docs.get_document(conn, doc_id)
        docs.post(conn, doc_id, allow_closed=_closed(user))
        audit.document_event(conn, actor(request, user), "doc_posted", before, docs.get_document(conn, doc_id))
    return _full(conn, doc_id, user)


@router.post("/{doc_id}/unpost", response_model=Document)
def unpost_document(doc_id: int, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    rights.require(user["rights"], f"{_doc_type(conn, doc_id, user)}.post")
    with conn.transaction():
        before = docs.get_document(conn, doc_id)
        docs.unpost(conn, doc_id, allow_closed=_closed(user))
        audit.document_event(conn, actor(request, user), "doc_unposted", before, docs.get_document(conn, doc_id))
    return _full(conn, doc_id, user)


@router.post("/{doc_id}/move", response_model=Document)
def move_document(doc_id: int, body: MoveIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    # Порядок в дне меняет результат проведения — нужно право проводить. В дне могут быть
    # документы чужих организаций и складов, поэтому переставлять может только тот, кто видит все.
    rights.require(user["rights"], f"{_doc_type(conn, doc_id, user)}.post")
    if not rights.unrestricted(user["scope"]):
        raise rights.RightsError("Переставлять документы в дне может только пользователь с доступом ко всем "
                                 "организациям и складам: в дне могут быть документы, которые вам не видны")
    with conn.transaction():
        before = docs.get_document(conn, doc_id)
        docs.move_in_day(conn, doc_id, body.position, allow_closed=_closed(user))
        audit.document_event(conn, actor(request, user), "doc_moved", before, docs.get_document(conn, doc_id),
                             details={"day_order": {"old": before["day_order"], "new": body.position}})
    return _full(conn, doc_id, user)
