"""«Кто что может», «глазами пользователя», временный доступ."""
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from core import rights, users
from core.users import AuthError, UserError
from tests.conftest import TEST_DSN

PWD = "Long-pass-1"


def test_temporary_access_ends(conn):
    owner = users.setup_first_admin(conn, "owner", "Clara Dubois", PWD)
    uid = users.create_user(conn, "audit", "Emma Laurent", PWD, must_change_password=False,
                            roles=[rights.role_id(conn, "auditor")])
    today = date.today()
    users.update_user(conn, uid, valid_until=today)
    token = users.create_session(conn, users.authenticate(conn, "audit", PWD, addr="10.0.0.1")["id"])
    assert users.session_user(conn, token)["valid_until"] == today
    with pytest.raises(AuthError, match="Срок доступа закончился"):
        users.authenticate(conn, "audit", PWD, now=datetime.now(timezone.utc) + timedelta(days=2), addr="10.0.0.2")
    conn.execute("UPDATE app_user SET valid_until = current_date - 1 WHERE id = %s", (uid,))
    assert users.session_user(conn, token) is None  # открытый сеанс тоже закрывается
    with pytest.raises(UserError, match="уже прошёл"):
        users.update_user(conn, uid, valid_until=today - timedelta(days=1))
    with pytest.raises(UserError, match="владельца"):
        users.update_user(conn, owner, valid_until=today + timedelta(days=5))
    users.update_user(conn, uid, valid_until=None)  # бессрочно
    assert users.authenticate(conn, "audit", PWD, addr="10.0.0.3")["id"] == uid
    assert len(rights.matrix(conn)) == 2


def test_view_as_never_shows_more_than_viewer_sees(conn):
    users.setup_first_admin(conn, "owner", "Clara Dubois", PWD)
    adm = users.create_user(conn, "itadmin", "Ivo Admin", PWD, roles=[rights.role_id(conn, "admin")])
    chief = users.create_user(conn, "chief", "Nora Weiss", PWD, roles=[rights.role_id(conn, "chief_accountant")])
    got, _ = rights.view_as(conn, adm, chief)
    assert "special.see_cost" in rights.effective_rights(conn, chief)
    assert "special.see_cost" not in got  # администратор себестоимость не видит — и глазами главбуха тоже
    assert "sale.post" in got  # кнопки — как у главбуха (выполнить их в этом режиме нельзя)
    assert "users.view" not in got  # раздела «Пользователи» у главбуха нет


def test_intersect_scope():
    a = {"organizations": None, "warehouses": {1, 2}}
    b = {"organizations": {5}, "warehouses": {2, 3}}
    assert rights.intersect_scope(a, b) == {"organizations": {5}, "warehouses": {2}}
    assert rights.intersect_scope(b, {"organizations": {6}, "warehouses": None})["organizations"] == set()
    assert not rights.in_scope({"organizations": set(), "warehouses": None}, 5)


def test_api_matrix_view_as_and_valid_until(conn):
    with TestClient(create_app(TEST_DSN)) as owner, TestClient(create_app(TEST_DSN)) as sales:
        owner.post("/api/auth/setup", json={"login": "owner", "full_name": "Clara Dubois", "password": PWD})
        roles = {r["code"]: r["id"] for r in owner.get("/api/roles").json()}
        org = owner.post("/api/organizations", json={"name": "Keller Logistics"}).json()["id"]
        owner.post("/api/organizations", json={"name": "Dubois Trading"})
        uid = owner.post("/api/users", json={"login": "dkeller", "full_name": "Daniel Keller",
                                             "password": "Temp-pass-1", "roles": [roles["sales"]]}).json()["id"]
        owner.put(f"/api/users/{uid}/access", json={"organizations": [org]})

        m = {u["login"]: u for u in owner.get("/api/rights/matrix").json()}
        assert "sale.post" in m["dkeller"]["rights"] and "special.see_cost" not in m["dkeller"]["rights"]
        assert m["dkeller"]["organizations"] == [org]

        st = owner.post("/api/auth/view-as", json={"user_id": uid}).json()
        assert st["user"]["viewing_as"]["full_name"] == "Daniel Keller"
        assert "users.view" not in st["user"]["rights"] and "special.see_cost" not in st["user"]["rights"]
        assert [o["id"] for o in owner.get("/api/organizations").json()] == [org]
        assert owner.get("/api/users").status_code == 403
        r = owner.post("/api/organizations", json={"name": "New Org"})
        assert r.status_code == 403 and "глазами" in r.json()["message"]
        st = owner.post("/api/auth/view-as", json={"user_id": None}).json()
        assert st["user"]["viewing_as"] is None and len(owner.get("/api/organizations").json()) == 2
        events = [e["event"] for e in owner.get("/api/history").json()]
        assert "view_as_started" in events and "view_as_ended" in events

        sales.post("/api/auth/login", json={"login": "dkeller", "password": "Temp-pass-1"})
        sales.post("/api/auth/password", json={"old_password": "Temp-pass-1", "new_password": PWD})
        assert sales.post("/api/auth/view-as", json={"user_id": 1}).status_code == 403  # нет права users.view

        r = owner.put(f"/api/users/{uid}", json={"valid_until": str(date.today())})
        assert r.status_code == 200 and r.json()["valid_until"] == str(date.today())
        r = owner.put(f"/api/users/{uid}", json={"full_name": "Daniel Keller"})
        assert r.json()["valid_until"] == str(date.today())  # не передано — не меняется
        assert owner.put(f"/api/users/{uid}", json={"valid_until": None}).json()["valid_until"] is None
