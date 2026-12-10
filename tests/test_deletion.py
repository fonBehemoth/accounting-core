"""Пометка на удаление и удаление помеченных объектов."""
import pytest

from core import catalogs
from core import counterparties as cps
from core import deletion
from core import documents as docs
from core import organizations
from core import register as reg
from core.documents import ISSUE, PURCHASE, RECEIPT, Line
from core.errors import DocumentError, NegativeBalanceError
from tests.conftest import d, day


def receipt(conn, data, dd, qty, post=True, product="coffee"):
    return docs.create_document(conn, RECEIPT, None, d(dd), data["main"], [Line(data[product], qty, 10)], post=post)


def issue(conn, data, dd, qty, post=True):
    return docs.create_document(conn, ISSUE, None, d(dd), data["main"], [Line(data["coffee"], qty)], post=post)


def bal(conn, data):
    return reg.balance(conn, data["main"], data["coffee"])


# --- Документы ------------------------------------------------------------------------------

def test_mark_unposts_document(conn, data):
    doc = receipt(conn, data, 1, 10)
    deletion.set_mark(conn, "document", doc, True)
    got = docs.get_document(conn, doc)
    assert got["deletion_mark"] is True and got["posted"] is False
    assert bal(conn, data) == 0


def test_mark_respects_negative_balance(conn, data):
    doc = receipt(conn, data, 1, 10)
    issue(conn, data, 2, 7)
    with pytest.raises(NegativeBalanceError, match="нельзя пометить на удаление") as e:
        deletion.set_mark(conn, "document", doc, True)
    assert e.value.shortages
    got = docs.get_document(conn, doc)
    assert got["deletion_mark"] is False and got["posted"] is True
    assert bal(conn, data) == 3


def test_unmark_does_not_post(conn, data):
    doc = receipt(conn, data, 1, 10)
    deletion.set_mark(conn, "document", doc, True)
    deletion.set_mark(conn, "document", doc, False)
    got = docs.get_document(conn, doc)
    assert got["deletion_mark"] is False and got["posted"] is False
    docs.post(conn, doc)
    assert bal(conn, data) == 10


def test_marked_document_cannot_be_posted_or_changed(conn, data):
    doc = receipt(conn, data, 1, 10, post=False)
    deletion.set_mark(conn, "document", doc, True)
    with pytest.raises(DocumentError, match="помечен на удаление"):
        docs.post(conn, doc)
    with pytest.raises(DocumentError, match="помечен на удаление"):
        docs.update_document(conn, doc, lines=[Line(data["coffee"], 5)])


def test_delete_marked_document_compacts_day_and_keeps_numbers(conn, data):
    first = receipt(conn, data, 1, 10, post=False)
    second = receipt(conn, data, 1, 5, post=False)
    third = receipt(conn, data, 1, 1, post=False)
    deletion.set_mark(conn, "document", second, True)
    result = deletion.delete_marked(conn)
    assert [o["id"] for o in result["deleted"]] == [second]
    assert [(r["id"], r["day_order"]) for r in docs.list_day(conn, day(1))] == [(first, 1), (third, 2)]
    # Номер удалённого документа повторно не выдаётся.
    new = receipt(conn, data, 2, 1, post=False)
    assert docs.get_document(conn, new)["number"] == "КЛ-ОП-2026-000004"


def test_only_marked_document_can_be_deleted(conn, data):
    doc = receipt(conn, data, 1, 10, post=False)
    with pytest.raises(DocumentError, match="помеченный"):
        docs.delete_marked_document(conn, doc)


# --- Справочники ----------------------------------------------------------------------------

def test_marked_catalog_items_cannot_be_chosen(conn, data):
    sup = cps.create_counterparty(conn, "Dubois Supplies", "14360570")
    deletion.set_mark(conn, "product", data["tea"], True)
    deletion.set_mark(conn, "warehouse", data["branch"], True)
    deletion.set_mark(conn, "counterparty", sup, True)
    with pytest.raises(DocumentError, match="Green tea"):
        receipt(conn, data, 1, 1, product="tea")
    with pytest.raises(DocumentError, match="Склад"):
        docs.create_document(conn, RECEIPT, None, d(1), data["branch"], [Line(data["coffee"], 1)])
    with pytest.raises(DocumentError, match="Контрагент"):
        docs.create_document(conn, PURCHASE, None, d(1), data["main"], [Line(data["coffee"], 1)],
                             counterparty_id=sup)
    doc = receipt(conn, data, 1, 1)
    with pytest.raises(DocumentError, match="Green tea"):
        docs.update_document(conn, doc, lines=[Line(data["tea"], 1, 10)])
    with pytest.raises(DocumentError, match="Склад"):
        docs.update_document(conn, doc, warehouse_id=data["branch"])


def test_marked_organization_cannot_be_chosen(conn, data):
    other = organizations.create_organization(conn, "Dubois Trade LLC")
    deletion.set_mark(conn, "organization", other, True)
    with pytest.raises(DocumentError, match="Организация"):
        docs.create_document(conn, RECEIPT, None, d(1), data["main"], [Line(data["coffee"], 1)],
                             organization_id=other)
    # Единственная непомеченная организация подставляется сама.
    doc = receipt(conn, data, 1, 1)
    assert docs.get_document(conn, doc)["organization_id"] == data["org"]


def test_document_with_item_marked_later_still_works(conn, data):
    doc = receipt(conn, data, 1, 10, product="tea")
    deletion.set_mark(conn, "product", data["tea"], True)
    docs.update_document(conn, doc, lines=[Line(data["tea"], 12, 10)])  # уже выбранный товар остаётся
    docs.post(conn, doc)
    assert reg.balance(conn, data["main"], data["tea"]) == 12


def test_delete_marked_keeps_referenced_items(conn, data):
    receipt(conn, data, 1, 10, product="tea")
    deletion.set_mark(conn, "product", data["tea"], True)
    deletion.set_mark(conn, "product", data["coffee"], True)
    result = deletion.delete_marked(conn)
    assert [o["id"] for o in result["deleted"]] == [data["coffee"]]
    [kept] = result["kept"]
    assert kept["id"] == data["tea"]
    assert "Оприходование товаров КЛ-ОП-2026-000001 от 01.12.2026" in kept["reason"]
    assert [p["id"] for p in catalogs.list_products(conn)] == [data["tea"]]


def test_document_and_its_items_deleted_together(conn, data):
    doc = receipt(conn, data, 1, 10, product="tea")
    deletion.set_mark(conn, "document", doc, True)
    deletion.set_mark(conn, "product", data["tea"], True)
    deletion.set_mark(conn, "warehouse", data["main"], True)
    result = deletion.delete_marked(conn)
    assert {(o["kind"], o["id"]) for o in result["deleted"]} == {
        ("document", doc), ("product", data["tea"]), ("warehouse", data["main"])}
    assert result["kept"] == []
    assert deletion.list_marked(conn) == []


def test_list_marked_shows_documents_first(conn, data):
    doc = receipt(conn, data, 1, 10, post=False)
    deletion.set_mark(conn, "product", data["coffee"], True)
    deletion.set_mark(conn, "document", doc, True)
    marked = deletion.list_marked(conn)
    assert [(o["kind"], o["name"]) for o in marked] == [
        ("document", "Оприходование товаров КЛ-ОП-2026-000001 от 01.12.2026"), ("product", "Coffee beans 1 kg")]


def test_lists_show_mark(conn, data):
    deletion.set_mark(conn, "product", data["coffee"], True)
    marks = {p["id"]: p["deletion_mark"] for p in catalogs.list_products(conn)}
    assert marks == {data["coffee"]: True, data["tea"]: False}


def test_unknown_kind_and_missing_object(conn, data):
    with pytest.raises(deletion.DeletionError):
        deletion.set_mark(conn, "planet", 1, True)
    with pytest.raises(deletion.DeletionError):
        deletion.set_mark(conn, "product", 999999, True)
