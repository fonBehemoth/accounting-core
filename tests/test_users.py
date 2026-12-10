import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from core import rights, users
from core.users import AuthError, UserError
from tests.conftest import TEST_DSN

PWD = "Long-pass-1"


def test_password_is_stored_as_hash(conn):
    uid = users.create_user(conn, "dkeller", "Daniel Keller", PWD)
    stored = conn.execute("SELECT password_hash FROM app_user WHERE id = %s", (uid,)).fetchone()["password_hash"]
    assert PWD not in stored and stored.startswith("scrypt$")
    assert users.check_password(PWD, stored) and not users.check_password("wrong-pass", stored)


def test_login_rules(conn):
    users.create_user(conn, "DKeller", "Daniel Keller", PWD)
    with pytest.raises(UserError, match="занят"):
        users.create_user(conn, "dkeller", "Other", PWD)  # без учёта регистра
    with pytest.raises(UserError, match="не короче"):
        users.create_user(conn, "cdubois", "Clara Dubois", "short")
    with pytest.raises(UserError, match="совпадать"):
        users.create_user(conn, "cdubois1", "Clara Dubois", "cdubois1")
    with pytest.raises(UserError, match="пробел"):
        users.create_user(conn, "clara dubois", "Clara Dubois", PWD)
    assert users.authenticate(conn, "DKELLER", PWD)["full_name"] == "Daniel Keller"


def test_wrong_password_does_not_tell_which_part_is_wrong(conn):
    users.create_user(conn, "dkeller", "Daniel Keller", PWD)
    with pytest.raises(AuthError) as a:
        users.authenticate(conn, "dkeller", "bad-password", addr="10.0.0.1")
    with pytest.raises(AuthError) as b:
        users.authenticate(conn, "nobody", PWD, addr="10.0.0.2")
    assert str(a.value) == str(b.value) == "Неверный логин или пароль"


def test_failures_slow_down_computer_not_login(conn):
    users.create_user(conn, "dkeller", "Daniel Keller", PWD)
    t = datetime.now(timezone.utc)
    with pytest.raises(AuthError, match="Неверный"):
        users.authenticate(conn, "dkeller", "bad-password", t, addr="10.0.0.66")
    with pytest.raises(AuthError, match="через 1 с"):  # сразу с того же компьютера — пауза
        users.authenticate(conn, "dkeller", PWD, t, addr="10.0.0.66")
    for i in range(1, 4):  # пауза растёт: 2, 4, 8 с
        t += timedelta(seconds=2 ** (i - 1) + 0.1)
        with pytest.raises(AuthError, match="Неверный"):
            users.authenticate(conn, "dkeller", "bad-password", t, addr="10.0.0.66")
    with pytest.raises(AuthError, match="через 8 с"):
        users.authenticate(conn, "dkeller", PWD, t + timedelta(seconds=0.5), addr="10.0.0.66")
    # Владелец логина с другого компьютера входит без помех.
    assert users.authenticate(conn, "dkeller", PWD, t, addr="10.0.0.5")["login"] == "dkeller"


def test_many_failures_from_many_computers_slow_login_and_signal(conn):
    users.create_user(conn, "dkeller", "Daniel Keller", PWD)
    t = datetime.now(timezone.utc)
    for i in range(10):
        with pytest.raises(AuthError, match="Неверный"):
            users.authenticate(conn, "dkeller", "bad-password", t, addr=f"10.0.1.{i}")
    with pytest.raises(AuthError, match="Повторите через"):  # логин замедлен, но не заблокирован
        users.authenticate(conn, "dkeller", PWD, t, addr="10.0.0.5")
    assert users.authenticate(conn, "dkeller", PWD, t + timedelta(seconds=2), addr="10.0.0.5")
    ev = conn.execute("SELECT event, details FROM audit_log WHERE event = 'login_slowed'").fetchall()
    assert len(ev) == 1 and ev[0]["details"] == {"login": "dkeller", "failures": 10}


def test_blocked_user_cannot_login_and_loses_sessions(conn):
    users.create_user(conn, "admin", "Clara Dubois", PWD, roles=[rights.role_id(conn, "admin")])
    uid = users.create_user(conn, "dkeller", "Daniel Keller", PWD, must_change_password=False)
    token = users.create_session(conn, uid)
    assert users.session_user(conn, token)["id"] == uid
    users.update_user(conn, uid, blocked=True)
    assert users.session_user(conn, token) is None
    with pytest.raises(AuthError, match="заблокирован"):
        users.authenticate(conn, "dkeller", PWD)


def test_last_user_manager_cannot_be_blocked_or_lose_right(conn):
    admin = rights.role_id(conn, "admin")
    a = users.create_user(conn, "admin", "Clara Dubois", PWD, roles=[admin])
    with pytest.raises(rights.RoleError, match="некому управлять"):
        users.update_user(conn, a, blocked=True)
    with pytest.raises(rights.RoleError, match="некому управлять"):
        rights.set_user_access(conn, a, roles=[rights.role_id(conn, "accountant")])
    with pytest.raises(rights.RoleError, match="некому управлять"):
        rights.set_user_access(conn, a, overrides={"users.edit": False})
    with pytest.raises(rights.RoleError, match="некому управлять"):
        rights.update_role(conn, admin, rights=["stock.view"])
    b = users.create_user(conn, "admin2", "Daniel Keller", PWD, roles=[admin])
    rights.set_user_access(conn, a, roles=[])
    assert not rights.can_manage_users(conn, a) and rights.can_manage_users(conn, b)


def test_reset_password_requires_change(conn):
    uid = users.create_user(conn, "dkeller", "Daniel Keller", PWD, must_change_password=False)
    users.reset_password(conn, uid, "Temp-pass-1")
    assert users.get_user(conn, uid)["must_change_password"]
    with pytest.raises(UserError, match="отличаться"):
        users.change_own_password(conn, uid, "Temp-pass-1", "Temp-pass-1")
    with pytest.raises(UserError, match="Текущий пароль"):
        users.change_own_password(conn, uid, "wrong", "New-pass-22")
    users.change_own_password(conn, uid, "Temp-pass-1", "New-pass-22")
    assert not users.authenticate(conn, "dkeller", "New-pass-22")["must_change_password"]


def test_first_admin_only_once(conn):
    users.setup_first_admin(conn, "admin", "Clara Dubois", PWD)
    with pytest.raises(UserError, match="уже создан"):
        users.setup_first_admin(conn, "admin2", "Daniel Keller", PWD)


@pytest.fixture
def client(conn):
    with TestClient(create_app(TEST_DSN)) as c:
        yield c


def test_api_requires_login_and_first_setup(client):
    assert client.get("/api/products").status_code == 401
    st = client.get("/api/auth/state").json()
    assert st == {"setup_needed": True, "dev_mode": False, "user": None, "pending_approvals": 0}
    r = client.post("/api/auth/setup", json={"login": "admin", "full_name": "Clara Dubois", "password": PWD})
    me = r.json()["user"]
    assert r.status_code == 200 and "users.edit" in me["rights"] and "sale.post" in me["rights"]
    assert client.get("/api/products").status_code == 200  # сеанс открыт
    assert client.post("/api/auth/setup", json={"login": "x", "full_name": "X", "password": PWD}).status_code == 400
    client.post("/api/auth/logout")
    assert client.get("/api/products").status_code == 401
    bad = client.post("/api/auth/login", json={"login": "admin", "password": "bad-password"})
    assert bad.status_code == 401 and bad.json()["message"] == "Неверный логин или пароль"
    time.sleep(1.1)  # после ошибки — пауза для этого компьютера
    assert client.post("/api/auth/login", json={"login": "admin", "password": PWD}).status_code == 200
    assert client.get("/api/products").status_code == 200


def test_api_user_management_and_forced_password_change(client):
    client.post("/api/auth/setup", json={"login": "admin", "full_name": "Clara Dubois", "password": PWD})
    sales = next(r["id"] for r in client.get("/api/roles").json() if r["code"] == "sales")
    r = client.post("/api/users", json={"login": "dkeller", "full_name": "Daniel Keller", "password": "Temp-pass-1",
                                        "roles": [sales]})
    assert r.status_code == 201 and r.json()["must_change_password"]
    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"login": "dkeller", "password": "Temp-pass-1"})
    blocked = client.get("/api/products")
    assert blocked.status_code == 403 and blocked.json()["error"] == "must_change_password"
    assert client.post("/api/auth/password", json={"old_password": "Temp-pass-1",
                                                   "new_password": "New-pass-22"}).status_code == 200
    assert client.get("/api/products").status_code == 200
    denied = client.get("/api/users")  # не администратор
    assert denied.status_code == 403 and "Нет права" in denied.json()["message"]


def test_dev_mode_logs_in_as_admin_without_password(conn):
    with TestClient(create_app(TEST_DSN, dev_autologin=True)) as c:
        st = c.get("/api/auth/state").json()
        assert st["dev_mode"] and st["user"]["login"] == "admin" and not st["user"]["has_password"]
        assert "users.edit" in st["user"]["rights"]
        assert c.get("/api/products").status_code == 200
