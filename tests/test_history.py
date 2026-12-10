import time

import pytest
from fastapi.testclient import TestClient
from psycopg.errors import RaiseException

from api.app import create_app
from tests.conftest import TEST_DSN

PWD = "Long-pass-1"


@pytest.fixture
def admin(conn):
    with TestClient(create_app(TEST_DSN)) as c:
        c.post("/api/auth/setup", json={"login": "admin", "full_name": "Clara Dubois", "password": PWD})
        yield c


def test_document_history_who_when_what(admin):
    admin.post("/api/organizations", json={"name": "Keller Logistics"})
    wh = admin.post("/api/warehouses", json={"code": "WH-01", "name": "Main"}).json()["id"]
    p = admin.post("/api/products", json={"code": "P-001", "name": "Coffee"}).json()["id"]
    doc = admin.post("/api/documents", json={
        "doc_type": "receipt", "doc_date": "2026-12-05T10:00:00", "warehouse_id": wh, "post": True,
        "lines": [{"product_id": p, "quantity": "10", "price": "7"}]}).json()
    admin.put(f"/api/documents/{doc['id']}", json={"lines": [{"product_id": p, "quantity": "10", "price": "7.5"},
                                                             {"product_id": p, "quantity": "1", "price": "7"}]})
    admin.post(f"/api/documents/{doc['id']}/unpost")
    events = admin.get(f"/api/history?object_kind=document&object_id={doc['id']}").json()
    assert [e["event"] for e in events] == ["doc_unposted", "doc_changed", "doc_posted", "doc_created"]
    assert all(e["user_login"] == "admin" and e["object_name"] == "Оприходование товаров КЛ-ОП-2026-000001" for e in events)
    changed = events[1]["details"]["changes"]
    assert {"line": 1, "field": "price", "old": "7", "new": "7.5"} in changed
    assert any(c.get("line") == 2 and "added" in c for c in changed)
    assert {"field": "amount", "old": "70", "new": "82"} in changed


def test_login_and_rights_events(admin):
    admin.post("/api/auth/logout")
    admin.post("/api/auth/login", json={"login": "admin", "password": "wrong-pass"})
    time.sleep(1.1)  # пауза после ошибки для этого компьютера
    admin.post("/api/auth/login", json={"login": "admin", "password": PWD})
    roles = {r["code"]: r["id"] for r in admin.get("/api/roles").json()}
    uid = admin.post("/api/users", json={"login": "dkeller", "full_name": "Daniel Keller", "password": "Temp-pass-1",
                                         "roles": [roles["sales"]]}).json()["id"]
    admin.put(f"/api/users/{uid}/access", json={"roles": [roles["sales"], roles["purchasing"]],
                                                "overrides": {"special.see_cost": False}})
    admin.put(f"/api/users/{uid}", json={"blocked": True})
    ev = admin.get("/api/history").json()
    kinds = [e["event"] for e in ev]
    assert kinds[:5] == ["user_blocked", "access_changed", "access_changed", "user_created", "login"]
    failed = next(e for e in ev if e["event"] == "login_failed")
    assert failed["details"]["login"] == "admin" and failed["client_addr"] and "wrong-pass" not in str(failed)
    access = ev[1]["details"]["changes"]
    assert {"field": "roles", "old": [roles["sales"]], "new": sorted([roles["sales"], roles["purchasing"]])} in access
    assert {"field": "overrides", "old": {}, "new": {"special.see_cost": False}} in access


def test_history_cannot_be_changed(conn, admin):
    with pytest.raises(RaiseException, match="только дополняется"):
        conn.execute("UPDATE audit_log SET user_login = 'x'")
    with pytest.raises(RaiseException, match="только дополняется"):
        conn.execute("DELETE FROM audit_log")
    with pytest.raises(RaiseException, match="только дополняется"):
        conn.execute("TRUNCATE audit_log")


def test_history_needs_right(admin):
    roles = {r["code"]: r["id"] for r in admin.get("/api/roles").json()}
    admin.post("/api/users", json={"login": "dkeller", "full_name": "Daniel Keller", "password": "Temp-pass-1",
                                   "roles": [roles["sales"]]})
    with TestClient(create_app(TEST_DSN)) as c:
        c.post("/api/auth/login", json={"login": "dkeller", "password": "Temp-pass-1"})
        c.post("/api/auth/password", json={"old_password": "Temp-pass-1", "new_password": PWD})
        assert c.get("/api/history").status_code == 403
