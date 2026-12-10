import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from tests.conftest import TEST_DSN


@pytest.fixture
def client(conn):  # conn очищает базу перед тестом
    with TestClient(create_app(TEST_DSN, dev_autologin=True)) as c:
        yield c


@pytest.fixture
def ids(client):
    org = client.post("/api/organizations", json={"name": "Keller Logistics"}).json()
    assert org["prefix"] == "КЛ"
    wh = client.post("/api/warehouses", json={"code": "WH-01", "name": "Main warehouse"}).json()["id"]
    coffee = client.post("/api/products", json={"code": "P-001", "name": "Coffee beans 1 kg"}).json()["id"]
    return {"wh": wh, "coffee": coffee}


def doc(client, ids, doc_type, day, qty, post=True):
    return client.post("/api/documents", json={
        "doc_type": doc_type, "doc_date": f"2026-12-{day:02d}T10:00:00",
        "warehouse_id": ids["wh"], "post": post,
        "lines": [{"product_id": ids["coffee"], "quantity": str(qty),
                   "price": None if doc_type == "issue" else "10"}],
    })


def test_catalogs_crud_and_duplicate_code(client):
    r = client.post("/api/products", json={"code": "P-1", "name": "Tea"})
    assert r.status_code == 201
    pid = r.json()["id"]
    assert client.put(f"/api/products/{pid}", json={"code": "P-1", "name": "Green tea"}).status_code == 200
    assert client.get("/api/products").json() == [{"id": pid, "code": "P-1", "name": "Green tea", "deletion_mark": False, "vat_rate_id": None}]
    dup = client.post("/api/products", json={"code": "P-1", "name": "Other"})
    assert dup.status_code == 400 and "уже занят" in dup.json()["message"]
    assert client.post("/api/warehouses", json={"code": "", "name": "X"}).status_code == 400


def test_document_lifecycle_and_auto_number(client, ids):
    r = doc(client, ids, "receipt", 1, 10)
    assert r.status_code == 201
    d = r.json()
    assert d["number"] == "КЛ-ОП-2026-000001" and d["posted"] and d["day_order"] == 1
    assert d["lines"][0]["product"] == "Coffee beans 1 kg"
    assert doc(client, ids, "receipt", 1, 1).json()["number"] == "КЛ-ОП-2026-000002"
    assert doc(client, ids, "issue", 2, 1).json()["number"] == "КЛ-СП-2026-000001"

    assert client.post(f"/api/documents/{d['id']}/unpost").json()["posted"] is False
    assert client.post(f"/api/documents/{d['id']}/post").json()["posted"] is True
    upd = client.put(f"/api/documents/{d['id']}", json={
        "lines": [{"product_id": ids["coffee"], "quantity": "12.5", "price": "10"}]})
    assert upd.json()["lines"][0]["quantity"] == "12.500"


def test_negative_balance_returns_409_with_details(client, ids):
    doc(client, ids, "receipt", 1, 10)
    doc(client, ids, "issue", 20, 8)  # КЛ-СП-2026-000001
    r = doc(client, ids, "issue", 10, 3)
    assert r.status_code == 409
    body = r.json()
    assert body["error"] == "negative_balance"
    assert body["shortages"][0]["number"] == "КЛ-СП-2026-000001"
    assert body["shortages"][0]["balance"] == "-1.000"
    assert "Списание КЛ-СП-2026-000001" in body["message"]


def test_balances_turnovers_and_day_list(client, ids):
    doc(client, ids, "receipt", 1, 10)
    doc(client, ids, "issue", 5, 3)
    end = client.get("/api/stock/balances", params={"on": "2026-12-05"}).json()
    start = client.get("/api/stock/balances", params={"on": "2026-12-05", "boundary": "start"}).json()
    assert end[0]["balance"] == "7.000" and end[0]["warehouse"] == "Main warehouse"
    assert end[0]["organization"] == "Keller Logistics"
    other = client.post("/api/organizations", json={"name": "Dubois Trade"}).json()["id"]
    assert client.get("/api/stock/balances", params={"organization_id": other}).json() == []
    assert start[0]["balance"] == "10.000"
    t = client.get("/api/stock/turnovers", params={"start": "2026-12-02", "end": "2026-12-31"}).json()
    assert (t[0]["opening"], t[0]["receipt"], t[0]["expense"], t[0]["closing"]) == \
        ("10.000", "0", "3.000", "7.000")
    lst = client.get("/api/documents", params={"start": "2026-12-01", "end": "2026-12-31"}).json()
    assert [x["doc_type"] for x in lst] == ["receipt", "issue"]


def test_move_in_day(client, ids):
    i = doc(client, ids, "issue", 5, 3, post=False).json()
    doc(client, ids, "receipt", 5, 3)
    assert client.post(f"/api/documents/{i['id']}/post").status_code == 409
    assert client.post(f"/api/documents/{i['id']}/move", json={"position": 2}).json()["day_order"] == 2
    assert client.post(f"/api/documents/{i['id']}/post").status_code == 200


def test_not_found_and_validation(client, ids):
    assert client.get("/api/documents/999").status_code == 404
    bad = client.post("/api/documents", json={
        "doc_type": "receipt", "doc_date": "2026-12-01", "warehouse_id": ids["wh"],
        "lines": [{"product_id": ids["coffee"], "quantity": "0"}]})
    assert bad.status_code == 422
    empty = client.post("/api/documents", json={
        "doc_type": "receipt", "doc_date": "2026-12-01", "warehouse_id": ids["wh"], "lines": []})
    assert empty.status_code == 400


def test_unknown_warehouse_is_400(client, ids):
    r = client.post("/api/documents", json={
        "doc_type": "receipt", "doc_date": "2026-12-01", "warehouse_id": 999,
        "lines": [{"product_id": ids["coffee"], "quantity": "1"}]})
    assert r.status_code == 400 and "несуществующий" in r.json()["message"]


def test_number_cannot_be_set_through_api(client, ids):
    r = client.post("/api/documents", json={
        "doc_type": "receipt", "number": "MY-1", "doc_date": "2026-12-01", "warehouse_id": ids["wh"],
        "lines": [{"product_id": ids["coffee"], "quantity": "1", "price": "10"}]})
    assert r.json()["number"] == "КЛ-ОП-2026-000001"  # лишнее поле игнорируется


def test_organizations_api(client):
    assert client.get("/api/organizations/suggest-prefix", params={"name": "Dubois Trade SARL"}).json() == {"prefix": "ДТ"}
    a = client.post("/api/organizations", json={"name": "Dubois Trade", "prefix": "дт"}).json()
    assert a["prefix"] == "ДТ" and a["has_documents"] is False
    dup = client.post("/api/organizations", json={"name": "Other", "prefix": "ДТ"})
    assert dup.status_code == 400 and "уже занят" in dup.json()["message"]
    bad = client.post("/api/organizations", json={"name": "Other", "prefix": "D1"})
    assert bad.status_code == 400
    b = client.post("/api/organizations", json={"name": "Daniel Keller FOP"}).json()
    # Две организации — в документе организацию нужно указать явно.
    wh = client.post("/api/warehouses", json={"code": "W", "name": "W"}).json()["id"]
    p = client.post("/api/products", json={"code": "P", "name": "P"}).json()["id"]
    body = {"doc_type": "receipt", "doc_date": "2026-12-01", "warehouse_id": wh,
            "lines": [{"product_id": p, "quantity": "1", "price": "10"}]}
    assert client.post("/api/documents", json=body).status_code == 400
    d = client.post("/api/documents", json={**body, "organization_id": b["id"]}).json()
    assert d["number"] == f"{b['prefix']}-ОП-2026-000001" and d["organization"] == "Daniel Keller FOP"
    locked = client.put(f"/api/organizations/{b['id']}", json={"name": "Daniel Keller FOP", "prefix": "ДКФ"})
    assert locked.status_code == 400 and "не может быть изменён" in locked.json()["message"]
    renamed = client.put(f"/api/organizations/{b['id']}", json={"name": "Daniel Keller"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Daniel Keller"


def test_counterparties_api_and_document_counterparty(client, ids):
    sup = client.post("/api/counterparties", json={"name": "Clara Dubois Supplies", "code": "14360570"})
    assert sup.status_code == 201 and sup.json()["code"] == "14360570"
    assert client.post("/api/counterparties", json={"name": "No Code"}).status_code == 400
    bad = client.post("/api/counterparties", json={"name": "Typo Ltd", "code": "14360571"})
    assert bad.status_code == 400 and "контрольной цифры" in bad.json()["message"]
    dup = client.post("/api/counterparties", json={"name": "Copy", "code": "14360570"})
    assert dup.status_code == 409 and dup.json()["error"] == "possible_duplicate"
    assert dup.json()["matches"][0]["name"] == "Clara Dubois Supplies"
    similar = client.post("/api/counterparties", json={"name": "Clara Dubois Supplies LLC", "code": "00032129"})
    assert similar.status_code == 409 and similar.json()["matches"][0]["reason"] == "name"
    ok = client.post("/api/counterparties", json={"name": "Copy", "code": "14360570", "confirm_duplicate": True})
    assert ok.status_code == 201
    cid = sup.json()["id"]
    body = {"doc_type": "purchase", "doc_date": "2026-12-01", "warehouse_id": ids["wh"],
            "lines": [{"product_id": ids["coffee"], "quantity": "1", "price": "10"}], "post": True}
    no_cp = client.post("/api/documents", json=body)
    assert no_cp.status_code == 400 and "поставщика" in no_cp.json()["message"]
    d = client.post("/api/documents", json={**body, "counterparty_id": cid}).json()
    assert d["counterparty"] == "Clara Dubois Supplies" and d["number"] == "КЛ-ПН-2026-000001"
    lst = client.get("/api/documents", params={"start": "2026-12-01", "end": "2026-12-01"}).json()
    assert lst[0]["counterparty"] == "Clara Dubois Supplies"
    # Изменение без поля контрагента его не трогает; очистить в поступлении нельзя.
    assert client.put(f"/api/documents/{d['id']}", json={"doc_date": "2026-12-01T12:00"}).json()["counterparty_id"] == cid
    assert client.put(f"/api/documents/{d['id']}", json={"counterparty_id": None}).status_code == 400


def test_foreign_counterparty_api(client):
    assert {"code": "PL", "name": "Польша"} in client.get("/api/counterparties/countries").json()
    r = client.post("/api/counterparties", json={"name": "Keller Sp. z o.o.", "country": "PL", "code": "PL5260250274"})
    assert r.status_code == 201 and r.json()["country"] == "PL"
    ua = client.post("/api/counterparties", json={"name": "Dubois Ukraine", "code": "14360570"}).json()
    assert ua["country"] == "UA"


def test_deletion_marks(client, ids):
    d1 = doc(client, ids, "receipt", 1, 10).json()
    doc(client, ids, "issue", 2, 7)
    # Пометка проведённого документа распроводит его — и упирается в остатки.
    r = client.post(f"/api/documents/{d1['id']}/mark", json={"mark": True})
    assert r.status_code == 409 and r.json()["error"] == "negative_balance"
    d2 = doc(client, ids, "receipt", 3, 1).json()
    assert client.post(f"/api/documents/{d2['id']}/mark", json={"mark": True}).status_code == 204
    got = client.get(f"/api/documents/{d2['id']}").json()
    assert got["deletion_mark"] is True and got["posted"] is False
    assert client.post(f"/api/documents/{d2['id']}/post").status_code == 400
    assert client.post(f"/api/products/{ids['coffee']}/mark", json={"mark": True}).status_code == 204
    assert client.get("/api/products").json()[0]["deletion_mark"] is True
    assert client.post("/api/products/999/mark", json={"mark": True}).status_code == 404
    assert client.post("/api/planets/1/mark", json={"mark": True}).status_code == 422
    marked = client.get("/api/deletion/marked").json()
    assert [(m["kind"], m["title"]) for m in marked] == [("document", "Документ"), ("product", "Товар")]
    result = client.post("/api/deletion/delete-marked").json()
    assert [m["id"] for m in result["deleted"]] == [d2["id"]]
    assert result["kept"][0]["id"] == ids["coffee"] and "используется" in result["kept"][0]["reason"]
    assert client.get(f"/api/documents/{d2['id']}").status_code == 404


def test_currencies_and_rates(client):
    [base] = client.get("/api/currencies").json()
    assert base["code"] == "UAH" and base["is_base"] is True
    r = client.post("/api/currencies", json={"code": "eur"})
    assert r.status_code == 201 and r.json()["name"] == "Евро"
    eur = r.json()["id"]
    assert client.post("/api/currencies", json={"code": "EUR"}).status_code == 400
    rates = client.post(f"/api/currencies/{eur}/rates", json={"rate_date": "2026-12-01", "rate": "48.1"}).json()
    assert rates == [{"rate_date": "2026-12-01", "rate": "48.100000", "multiplicity": 1}]
    assert client.get("/api/currencies").json()[1]["last_rate"] == "48.100000"
    assert client.post(f"/api/currencies/{base['id']}/rates",
                       json={"rate_date": "2026-12-01", "rate": "1"}).status_code == 400
    assert client.delete(f"/api/currencies/{eur}/rates/2026-12-01").status_code == 204
    assert client.post(f"/api/currencies/{eur}/mark", json={"mark": True}).status_code == 204


def test_organization_cost_method(client):
    org = client.post("/api/organizations", json={"name": "Dubois Trade", "cost_method": "fifo"}).json()
    assert org["cost_method"] == "fifo"
    assert client.put(f"/api/organizations/{org['id']}", json={"name": "Dubois Trade", "cost_method": "lifo"}).status_code == 422


def test_prices_api(client, ids):
    kind = client.post("/api/price-kinds", json={"name": "Розничная"}).json()
    assert kind["is_default"] is True and kind["includes_vat"] is True
    assert client.post("/api/prices", json={"price_kind_id": kind["id"], "product_id": ids["coffee"],
                                           "price_date": "2026-12-01", "price": "540"}).status_code == 204
    rows = client.get("/api/prices", params={"price_kind_id": kind["id"], "on": "2026-12-31"}).json()
    assert rows[0]["price"] == "540.0000"
    sp = client.get("/api/prices/sale-price", params={"warehouse_id": ids["wh"], "product_id": ids["coffee"],
                                                      "on": "2026-12-02", "prices_include_vat": "false"}).json()
    assert sp["price"] == "450.0000"
    assert client.get("/api/prices/sale-price", params={"warehouse_id": ids["wh"], "product_id": ids["coffee"],
                                                        "on": "2026-11-30"}).json() is None
    wh = client.put(f"/api/warehouses/{ids['wh']}", json={"code": "WH-01", "name": "Main", "price_kind_id": kind["id"]})
    assert wh.json()["price_kind_id"] == kind["id"]


def test_retail_method_api(client, ids):
    org_id = client.get("/api/organizations").json()[0]["id"]
    org = client.put(f"/api/organizations/{org_id}", json={
        "name": "Keller Logistics LLC", "cost_method": "retail"}).json()
    assert org["cost_method"] == "retail"
    kind = client.post("/api/price-kinds", json={"name": "Розничная"}).json()
    for day, price in (("2026-12-01", "15"), ("2026-12-05", "18")):
        client.post("/api/prices", json={"price_kind_id": kind["id"], "product_id": ids["coffee"],
                                         "price_date": day, "price": price})
    assert doc(client, ids, "receipt", 1, 10).status_code == 201    # себестоимость 10, цена продажи 15
    lines = client.get("/api/documents/revaluation-lines", params={
        "organization_id": org_id, "warehouse_id": ids["wh"], "on": "2026-12-05"}).json()
    assert [(ln["quantity"], ln["old_price"], ln["price"]) for ln in lines] == [("10.000", "15.0000", "18.0000")]
    r = client.post("/api/documents", json={
        "doc_type": "revaluation", "doc_date": "2026-12-05T08:00:00", "warehouse_id": ids["wh"], "post": True,
        "lines": [{k: ln[k] for k in ("product_id", "quantity", "old_price", "price")} for ln in lines]})
    assert r.status_code == 201, r.text
    assert r.json()["number"].split("-")[1] == "ПЦ" and r.json()["amount"] == "30.00"
    [row] = client.get("/api/stock/retail").json()
    assert (row["retail"], row["vat"], row["margin"], row["cost"]) == ("180.00", "30.00", "50.00", "100.00")
    issue = doc(client, ids, "issue", 6, 4).json()
    ln = issue["lines"][0]
    assert (ln["retail_value"], ln["retail_vat"], ln["retail_margin"], ln["cost"]) == ("72.00", "12.00", "20.00", "40.00")


def test_revaluation_preview_shows_impairment(client, ids):
    org_id = client.get("/api/organizations").json()[0]["id"]
    client.put(f"/api/organizations/{org_id}", json={"name": "Keller Logistics", "cost_method": "retail"})
    kind = client.post("/api/price-kinds", json={"name": "Розничная"}).json()
    client.post("/api/prices", json={"price_kind_id": kind["id"], "product_id": ids["coffee"],
                                     "price_date": "2026-12-01", "price": "15"})
    doc(client, ids, "receipt", 1, 10)                                   # себестоимость 10
    r = client.post("/api/documents/calculate", json={
        "doc_type": "revaluation", "doc_date": "2026-12-05T08:00:00", "warehouse_id": ids["wh"],
        "organization_id": org_id,
        "lines": [{"product_id": ids["coffee"], "quantity": "10", "old_price": "15", "price": "9"}]})
    assert r.status_code == 200, r.text
    assert r.json()["lines"][0]["loss"] == "25.00"                     # 9 без НДС = 7.50; 10 × 2.50


def test_supplier_document_duplicate_asks_confirmation(client, ids):
    sup = client.post("/api/counterparties", json={"name": "Dubois Supplies", "code": "14360570"}).json()["id"]
    body = {"doc_type": "purchase", "doc_date": "2026-12-05T10:00:00", "warehouse_id": ids["wh"],
            "counterparty_id": sup, "supplier_doc_number": "1234", "supplier_doc_date": "2026-12-04",
            "lines": [{"product_id": ids["coffee"], "quantity": "1", "price": "10"}]}
    r = client.post("/api/documents", json=body)
    assert r.status_code == 201 and r.json()["supplier_doc_number"] == "1234"
    r = client.post("/api/documents", json=body)
    assert r.status_code == 409 and r.json()["error"] == "possible_duplicate"
    assert client.post("/api/documents", json={**body, "confirm_duplicate": True}).status_code == 201
