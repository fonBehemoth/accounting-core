import time
from contextlib import ExitStack

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from tests.conftest import TEST_DSN

PWD = "Long-pass-1"


@pytest.fixture
def setup(conn):
    stack = ExitStack()
    owner = stack.enter_context(TestClient(create_app(TEST_DSN)))
    owner.post("/api/auth/setup", json={"login": "owner", "full_name": "Clara Dubois", "password": PWD})
    org = owner.post("/api/organizations", json={"name": "Keller Logistics"}).json()["id"]
    roles = {r["code"]: r["id"] for r in owner.get("/api/roles").json()}

    def login(login, codes):
        r = owner.post("/api/users", json={"login": login, "full_name": login.title(), "password": "Temp-pass-1",
                                           "roles": [roles[c] for c in codes]}).json()
        c = stack.enter_context(TestClient(create_app(TEST_DSN)))
        c.post("/api/auth/login", json={"login": login, "password": "Temp-pass-1"})
        c.post("/api/auth/password", json={"old_password": "Temp-pass-1", "new_password": PWD})
        return c, r["id"]

    yield {"owner": owner, "login": login, "roles": roles, "org": org}
    stack.close()


def test_owner_actions_apply_at_once(setup):
    me = setup["owner"].get("/api/auth/state").json()["user"]
    assert me["is_owner"]
    _, uid = setup["login"]("dkeller", ["sales"])  # роли от владельца — сразу
    assert setup["owner"].get("/api/users").json()[1]["roles"] == [setup["roles"]["sales"]]


def test_admin_rights_change_waits_for_owner(setup):
    owner, roles = setup["owner"], setup["roles"]
    admin, _ = setup["login"]("itadmin", ["admin"])
    _, uid = setup["login"]("dkeller", ["sales"])
    r = admin.put(f"/api/users/{uid}/access", json={"roles": [roles["chief_accountant"]]})
    assert r.status_code == 202 and "подтверждение" in r.json()["message"]
    target = next(u for u in owner.get("/api/users").json() if u["id"] == uid)
    assert target["roles"] == [roles["sales"]]  # ещё не применено
    assert owner.get("/api/auth/state").json()["pending_approvals"] == 1
    change = owner.get("/api/approvals").json()[0]
    assert change["status"] == "pending" and change["requested_by_name"] == "Itadmin"
    assert admin.post(f"/api/approvals/{change['id']}/approve").status_code == 400  # не владелец
    assert owner.post(f"/api/approvals/{change['id']}/approve").json()["status"] == "approved"
    target = next(u for u in owner.get("/api/users").json() if u["id"] == uid)
    assert target["roles"] == [roles["chief_accountant"]]
    ev = owner.get(f"/api/history?object_kind=user&object_id={uid}").json()
    applied = next(e for e in ev if e["event"] == "access_changed" and e["details"].get("approved_by"))
    assert applied["user_login"] == "itadmin" and applied["details"]["approved_by"] == "owner"


def test_new_user_created_without_rights_until_approved(setup):
    admin, _ = setup["login"]("itadmin", ["admin"])
    r = admin.post("/api/users", json={"login": "mrossi", "full_name": "Marco Rossi", "password": "Temp-pass-1",
                                       "roles": [setup["roles"]["chief_accountant"]]})
    assert r.status_code == 201 and r.json()["roles"] == [] and "после подтверждения" in r.json()["notice"]


def test_password_reset_waits_and_can_be_rejected(setup):
    owner = setup["owner"]
    admin, _ = setup["login"]("itadmin", ["admin"])
    _, uid = setup["login"]("dkeller", ["chief_accountant"])
    assert admin.post(f"/api/users/{uid}/password", json={"password": "Hijack-pass-1"}).status_code == 202
    change = owner.get("/api/approvals").json()[0]
    assert "Hijack" not in str(change)
    assert owner.post(f"/api/approvals/{change['id']}/reject", json={"reason": "не просили"}).json()["status"] == "rejected"
    with TestClient(create_app(TEST_DSN)) as c:  # старый пароль работает, подменённый — нет
        assert c.post("/api/auth/login", json={"login": "dkeller", "password": "Hijack-pass-1"}).status_code == 401
        time.sleep(1.1)  # пауза после ошибки для этого компьютера
        assert c.post("/api/auth/login", json={"login": "dkeller", "password": PWD}).status_code == 200


def test_closed_period_and_role_rights_wait(setup):
    owner, org = setup["owner"], setup["org"]
    chief, _ = setup["login"]("chief", ["chief_accountant", "admin"])
    assert chief.put(f"/api/organizations/{org}/closed-until", json={"closed_until": "2026-11-30"}).status_code == 202
    assert owner.get("/api/organizations").json()[0]["closed_until"] is None
    assert chief.put(f"/api/roles/{setup['roles']['sales']}", json={"rights": ["stock.view"]}).status_code == 202
    own = chief.get("/api/approvals").json()
    assert len(own) == 2 and all(c["status"] == "pending" for c in own)
    assert chief.post(f"/api/approvals/{own[0]['id']}/reject", json={}).json()["status"] == "cancelled"  # отозвал


def test_owner_cannot_be_blocked_and_transfer(setup):
    owner = setup["owner"]
    me = owner.get("/api/auth/state").json()["user"]
    admin, admin_id = setup["login"]("itadmin", ["admin"])
    r = admin.put(f"/api/users/{me['id']}", json={"blocked": True})
    assert r.status_code == 400 and "Владельца заблокировать нельзя" in r.json()["message"]
    assert admin.post(f"/api/users/{admin_id}/make-owner").status_code == 400
    assert owner.post(f"/api/users/{admin_id}/make-owner").status_code == 204
    assert admin.get("/api/auth/state").json()["user"]["is_owner"]
