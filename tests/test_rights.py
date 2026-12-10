from contextlib import ExitStack

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from core import rights, users
from core.rights import RoleError
from tests.conftest import TEST_DSN

PWD = "Long-pass-1"


def test_builtin_roles(conn):
    names = [r["name"] for r in rights.list_roles(conn)]
    assert names == ["Администратор", "Главный бухгалтер", "Бухгалтер", "Менеджер по закупкам",
                     "Менеджер по продажам", "Кладовщик", "Руководитель", "Аудитор"]
    eff = lambda code: rights.effective_rights(conn, users.create_user(conn, code, code, PWD, roles=[rights.role_id(conn, code)]))
    admin, sales, store, director = eff("admin"), eff("sales"), eff("storekeeper"), eff("director")
    assert "users.edit" in admin and "sale.post" not in admin and "sale.edit" not in admin
    assert "sale.post" in sales and "special.see_sums" in sales and "special.see_cost" not in sales
    assert "purchase.edit" not in sales
    assert "issue.post" in store and "special.see_sums" not in store and "sale.view" in store
    assert "special.see_cost" in director and not any(r.endswith((".edit", ".post")) for r in director)


def test_roles_add_up_and_overrides_win(conn):
    uid = users.create_user(conn, "dkeller", "Daniel Keller", PWD,
                            roles=[rights.role_id(conn, "sales"), rights.role_id(conn, "purchasing")])
    eff = rights.effective_rights(conn, uid)
    assert {"sale.post", "purchase.post", "special.see_cost"} <= eff  # себестоимость — от закупок
    rights.set_user_access(conn, uid, overrides={"special.see_cost": False, "issue.view": True, "issue.edit": True})
    eff = rights.effective_rights(conn, uid)
    assert "special.see_cost" not in eff and {"issue.view", "issue.edit"} <= eff


def test_no_view_means_nothing_in_section_and_no_sums_means_no_cost(conn):
    uid = users.create_user(conn, "dkeller", "Daniel Keller", PWD, roles=[rights.role_id(conn, "accountant")])
    rights.set_user_access(conn, uid, overrides={"sale.view": False, "special.see_sums": False})
    eff = rights.effective_rights(conn, uid)
    assert not any(r.startswith("sale.") for r in eff) and "special.see_cost" not in eff


def test_edit_reset_copy_and_delete_roles(conn):
    store = rights.role_id(conn, "storekeeper")
    rights.update_role(conn, store, rights=["stock.view"], name="Склад")
    role = next(r for r in rights.list_roles(conn) if r["id"] == store)
    assert role["changed"] and role["name"] == "Склад"
    rights.reset_role(conn, store)
    role = next(r for r in rights.list_roles(conn) if r["id"] == store)
    assert not role["changed"] and role["name"] == "Кладовщик"
    with pytest.raises(RoleError, match="Готовую роль удалить нельзя"):
        rights.delete_role(conn, store)
    own = rights.create_role(conn, "Кладовщик с приходом", role["rights"] + ["receipt.edit"])
    uid = users.create_user(conn, "dkeller", "Daniel Keller", PWD, roles=[own])
    with pytest.raises(RoleError, match="назначена"):
        rights.delete_role(conn, own)
    with pytest.raises(RoleError, match="уже есть"):
        rights.create_role(conn, "кладовщик с приходом", [])
    with pytest.raises(RoleError, match="Неизвестные"):
        rights.create_role(conn, "X", ["sale.fly"])
    rights.set_user_access(conn, uid, roles=[])
    rights.delete_role(conn, own)


# ---------- Через API: что видит и может каждый ----------

@pytest.fixture
def world(conn):
    """Администратор (он же главный бухгалтер) заводит данные и пользователей; login(role) — клиент под ролью."""
    stack = ExitStack()
    admin = stack.enter_context(TestClient(create_app(TEST_DSN)))
    admin.post("/api/auth/setup", json={"login": "admin", "full_name": "Clara Dubois", "password": PWD})
    admin.post("/api/organizations", json={"name": "Keller Logistics"})
    wh = admin.post("/api/warehouses", json={"code": "WH-01", "name": "Main"}).json()["id"]
    coffee = admin.post("/api/products", json={"code": "P-001", "name": "Coffee"}).json()["id"]
    cp = admin.post("/api/counterparties", json={"name": "Dubois Foods", "code": "12345678",
                                                  "confirm_duplicate": True}).json()
    roles = {r["code"]: r["id"] for r in admin.get("/api/roles").json()}

    def body(doc_type, qty=5, price="10"):
        return {"doc_type": doc_type, "doc_date": "2026-12-05T10:00:00", "warehouse_id": wh, "post": True,
                "counterparty_id": cp.get("id") if doc_type in ("purchase", "sale") else None,
                "lines": [{"product_id": coffee, "quantity": str(qty), "price": None if doc_type == "issue" else price}]}

    receipt = admin.post("/api/documents", json=body("receipt", 10, "7")).json()
    sale = admin.post("/api/documents", json=body("sale", 2, "12")).json()

    def login(code, **overrides):
        admin.post("/api/users", json={"login": code, "full_name": code, "password": "Temp-pass-1", "roles": [roles[code]]})
        c = stack.enter_context(TestClient(create_app(TEST_DSN)))
        c.post("/api/auth/login", json={"login": code, "password": "Temp-pass-1"})
        c.post("/api/auth/password", json={"old_password": "Temp-pass-1", "new_password": PWD})
        return c

    yield {"admin": admin, "login": login, "body": body, "receipt": receipt, "sale": sale, "cp": cp}
    stack.close()


def test_sales_manager_sells_but_does_not_see_cost(world):
    c = world["login"]("sales")
    assert c.post("/api/documents", json=world["body"]("sale", 1, "12")).status_code == 201
    r = c.post("/api/documents", json=world["body"]("purchase"))
    assert r.status_code == 403 and r.json()["message"] == (
        "Нет права «Создавать и изменять — Поступление товаров». Обратитесь к администратору")
    line = c.get(f"/api/documents/{world['sale']['id']}").json()["lines"][0]
    assert line["price"] == "12.0000" and line["cost"] is None
    bal = c.get("/api/stock/balances").json()[0]
    assert bal["balance"] == "7.000" and bal["amount"] is None
    assert c.get("/api/stock/retail").status_code == 403
    assert c.get(f"/api/documents/{world['receipt']['id']}").status_code == 403  # оприходование не видит
    types = {d["doc_type"] for d in c.get("/api/documents?start=2026-12-01&end=2026-12-31").json()}
    assert types == {"sale"}


def test_storekeeper_sees_quantities_only(world):
    c = world["login"]("storekeeper")
    assert c.post("/api/documents", json=world["body"]("issue", 1)).status_code == 201
    assert c.post("/api/documents", json=world["body"]("receipt")).status_code == 403
    with pytest.raises(rights.RightsError, match="есть цены"):  # даже с личным правом на оприходование
        rights.require_doc_edit({"receipt.view", "receipt.edit"}, "receipt")
    doc = c.get(f"/api/documents/{world['sale']['id']}").json()
    assert doc["lines"][0]["quantity"] == "2.000" and doc["lines"][0]["price"] is None and doc["amount"] is None
    listed = c.get("/api/documents?start=2026-12-01&end=2026-12-31").json()
    assert all(d["amount"] is None for d in listed)
    assert c.get("/api/prices?price_kind_id=1&on=2026-12-05").status_code == 403


def test_director_only_looks(world):
    c = world["login"]("director")
    assert c.get(f"/api/documents/{world['sale']['id']}").json()["lines"][0]["cost"] is not None
    assert c.post(f"/api/documents/{world['sale']['id']}/unpost").status_code == 403
    assert c.post("/api/products", json={"code": "P-9", "name": "X"}).status_code == 403
    assert c.post(f"/api/documents/{world['sale']['id']}/mark", json={"mark": True}).status_code == 403


def test_delete_marked_only_in_allowed_sections(world):
    admin = world["admin"]
    admin.post(f"/api/documents/{world['sale']['id']}/mark", json={"mark": True})
    c = world["login"]("accountant")
    assert c.post("/api/deletion/delete-marked").status_code == 403
    r = admin.post("/api/deletion/delete-marked").json()
    assert [o["id"] for o in r["deleted"]] == [world["sale"]["id"]]


def test_admin_without_accounting_rights_cannot_post(world):
    admin = world["admin"]
    me = admin.get("/api/auth/state").json()["user"]
    admin_only = next(r["id"] for r in admin.get("/api/roles").json() if r["code"] == "admin")
    admin.put(f"/api/users/{me['id']}/access", json={"roles": [admin_only]})
    r = admin.post(f"/api/documents/{world['sale']['id']}/unpost")
    assert r.status_code == 403 and "Проводить — Реализация товаров" in r.json()["message"]
    assert admin.get("/api/users").status_code == 200


def test_access_limited_to_organization_and_warehouse(world):
    admin = world["admin"]
    other_org = admin.post("/api/organizations", json={"name": "Dubois Trade"}).json()["id"]
    wh2 = admin.post("/api/warehouses", json={"code": "WH-02", "name": "Branch"}).json()["id"]
    body = world["body"]("receipt", 3, "5")
    body.update(organization_id=other_org, warehouse_id=wh2)
    foreign = admin.post("/api/documents", json=body).json()
    c = world["login"]("accountant")
    me = c.get("/api/auth/state").json()["user"]
    keller = world["receipt"]["organization_id"]
    r = admin.put(f"/api/users/{me['id']}/access", json={"organizations": [keller], "warehouses": [world["receipt"]["warehouse_id"]]})
    assert r.json()["organizations"] == [keller]
    assert [o["id"] for o in c.get("/api/organizations").json()] == [keller]
    assert [w["id"] for w in c.get("/api/warehouses").json()] == [world["receipt"]["warehouse_id"]]
    listed = {d["id"] for d in c.get("/api/documents?start=2026-12-01&end=2026-12-31").json()}
    assert foreign["id"] not in listed and world["receipt"]["id"] in listed
    denied = c.get(f"/api/documents/{foreign['id']}")
    assert denied.status_code == 403 and "Нет доступа к организации «Dubois Trade»" in denied.json()["message"]
    assert c.post("/api/documents", json=body).status_code == 403
    assert {b["organization_id"] for b in c.get("/api/stock/balances").json()} == {keller}
    moved = c.post(f"/api/documents/{world['receipt']['id']}/move", json={"position": 1})
    assert moved.status_code == 403 and "ко всем организациям" in moved.json()["message"]
    admin.put(f"/api/users/{me['id']}/access", json={"organizations": [], "warehouses": []})  # снова все
    assert c.get(f"/api/documents/{foreign['id']}").status_code == 200


def test_closed_period_needs_special_right(world):
    admin = world["admin"]  # главный бухгалтер: право «Изменение в закрытом периоде» есть
    org = world["receipt"]["organization_id"]
    c = world["login"]("accountant")
    r = c.put(f"/api/organizations/{org}/closed-until", json={"closed_until": "2026-12-05"})
    assert r.status_code == 403
    assert admin.put(f"/api/organizations/{org}/closed-until", json={"closed_until": "2026-12-05"}).json()["closed_until"] == "2026-12-05"
    denied = c.post(f"/api/documents/{world['sale']['id']}/unpost")
    assert denied.status_code == 400 and "закрыт по 05.12.2026" in denied.json()["message"]
    calc = c.post("/api/documents/calculate", json=world["body"]("sale", 1, "12"))
    assert calc.status_code == 200  # расчёт итогов формы не меняет документы
    assert admin.post(f"/api/documents/{world['sale']['id']}/unpost").status_code == 200
