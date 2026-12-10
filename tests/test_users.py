from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from core import users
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
        users.authenticate(conn, "dkeller", "bad-password")
    with pytest.raises(AuthError) as b:
        users.authenticate(conn, "nobody", PWD)
    assert str(a.value) == str(b.value) == "Неверный логин или пароль"


def test_five_failures_lock_login_for_five_minutes(conn):
    users.create_user(conn, "dkeller", "Daniel Keller", PWD)
    now = datetime.now(timezone.utc)
    for _ in range(5):
        with pytest.raises(AuthError, match="Неверный"):
            users.authenticate(conn, "dkeller", "bad-password", now)
    with pytest.raises(AuthError, match="Слишком много"):
        users.authenticate(conn, "dkeller", PWD, now)  # даже верный пароль
    assert users.authenticate(conn, "dkeller", PWD, now + timedelta(minutes=6))


def test_blocked_user_cannot_login_and_loses_sessions(conn):
    users.create_user(conn, "admin", "Clara Dubois", PWD, is_admin=True)
    uid = users.create_user(conn, "dkeller", "Daniel Keller", PWD, must_change_password=False)
    token = users.create_session(conn, uid)
    assert users.session_user(conn, token)["id"] == uid
    users.update_user(conn, uid, blocked=True)
    assert users.session_user(conn, token) is None
    with pytest.raises(AuthError, match="заблокирован"):
        users.authenticate(conn, "dkeller", PWD)


def test_last_admin_cannot_be_blocked_or_demoted(conn):
    a = users.create_user(conn, "admin", "Clara Dubois", PWD, is_admin=True)
    with pytest.raises(UserError, match="последний администратор"):
        users.update_user(conn, a, blocked=True)
    with pytest.raises(UserError, match="последний администратор"):
        users.update_user(conn, a, is_admin=False)
    b = users.create_user(conn, "admin2", "Daniel Keller", PWD, is_admin=True)
    users.update_user(conn, a, is_admin=False)
    assert not users.get_user(conn, a)["is_admin"] and users.get_user(conn, b)["is_admin"]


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
    assert st == {"setup_needed": True, "dev_mode": False, "user": None}
    r = client.post("/api/auth/setup", json={"login": "admin", "full_name": "Clara Dubois", "password": PWD})
    assert r.status_code == 200 and r.json()["user"]["is_admin"]
    assert client.get("/api/products").status_code == 200  # сеанс открыт
    assert client.post("/api/auth/setup", json={"login": "x", "full_name": "X", "password": PWD}).status_code == 400
    client.post("/api/auth/logout")
    assert client.get("/api/products").status_code == 401
    bad = client.post("/api/auth/login", json={"login": "admin", "password": "bad-password"})
    assert bad.status_code == 401 and bad.json()["message"] == "Неверный логин или пароль"
    assert client.post("/api/auth/login", json={"login": "admin", "password": PWD}).status_code == 200
    assert client.get("/api/products").status_code == 200


def test_api_user_management_and_forced_password_change(client):
    client.post("/api/auth/setup", json={"login": "admin", "full_name": "Clara Dubois", "password": PWD})
    r = client.post("/api/users", json={"login": "dkeller", "full_name": "Daniel Keller", "password": "Temp-pass-1"})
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
        assert c.get("/api/products").status_code == 200
