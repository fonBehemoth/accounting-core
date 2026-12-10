"""Вход паролем домена Windows. Контроллер домена подменяется (настоящий AD — у первого клиента)."""
import time

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from core import approvals, domain, users
from core.domain import DomainError
from core.users import AuthError, UserError
from tests.conftest import TEST_DSN

PWD = "Long-pass-1"
CORP = {"url": "ldaps://dc.keller.local", "upn_suffix": "keller.local", "starttls": False}


@pytest.fixture
def ad(monkeypatch):
    """Подмена контроллера: пускает только dkeller@keller.local с паролем Win-pass-1."""
    calls = []

    def bind(url, user, password, starttls):
        calls.append((url, user))
        return user == "dkeller@keller.local" and password == "Win-pass-1"
    monkeypatch.setattr(domain, "_bind", bind)
    return calls


def test_settings_require_protected_connection():
    with pytest.raises(DomainError, match="открытым"):
        domain.validate("ldap://dc.keller.local", "keller.local", False)
    with pytest.raises(DomainError, match="ldaps"):
        domain.validate("dc.keller.local", "keller.local", False)
    with pytest.raises(DomainError, match="домен"):
        domain.validate("ldaps://dc.keller.local", "", False)
    assert domain.validate("ldap://dc.keller.local", "@keller.local", True)["upn_suffix"] == "keller.local"


def test_domain_user_logs_in_with_windows_password(conn, ad):
    domain.set_settings(conn, CORP)
    uid = users.create_user(conn, "dkeller", "Daniel Keller", "ignored-pass", domain=True)
    u = users.get_user(conn, uid)
    assert u["auth_kind"] == "domain" and not u["has_password"] and not u["must_change_password"]
    assert users.authenticate(conn, "DKeller", "Win-pass-1", addr="10.0.0.1")["id"] == uid
    assert ad[-1] == ("ldaps://dc.keller.local", "dkeller@keller.local")
    with pytest.raises(AuthError, match="Неверный"):
        users.authenticate(conn, "dkeller", "wrong-pass", addr="10.0.0.2")
    with pytest.raises(AuthError, match="Неверный"):
        users.authenticate(conn, "dkeller", "", addr="10.0.0.3")  # пустой пароль до контроллера не идёт
    assert len(ad) == 2


def test_blocked_in_program_even_if_domain_accepts(conn, ad):
    domain.set_settings(conn, CORP)
    uid = users.create_user(conn, "dkeller", "Daniel Keller", None, domain=True)
    users.update_user(conn, uid, blocked=True)
    with pytest.raises(AuthError, match="заблокирован"):
        users.authenticate(conn, "dkeller", "Win-pass-1", addr="10.0.0.1")


def test_domain_not_configured_or_unreachable(conn, monkeypatch):
    uid = users.create_user(conn, "dkeller", "Daniel Keller", None, domain=True)
    with pytest.raises(DomainError, match="не настроен"):
        users.authenticate(conn, "dkeller", "Win-pass-1", addr="10.0.0.1")
    domain.set_settings(conn, CORP)

    def down(*_):
        raise DomainError("Контроллер домена недоступен: timeout. Обратитесь к администратору")
    monkeypatch.setattr(domain, "_bind", down)
    with pytest.raises(DomainError, match="недоступен"):
        users.authenticate(conn, "dkeller", "Win-pass-1", addr="10.0.0.1")
    assert users.get_user(conn, uid)["last_login"] is None


def test_password_rules_for_domain_user(conn, ad):
    domain.set_settings(conn, CORP)
    owner = users.setup_first_admin(conn, "owner", "Clara Dubois", PWD)
    uid = users.create_user(conn, "dkeller", "Daniel Keller", None, domain=True)
    with pytest.raises(UserError, match="Windows"):
        users.change_own_password(conn, uid, "Win-pass-1", "New-pass-12")
    with pytest.raises(UserError, match="паролем программы"):
        users.transfer_owner(conn, owner, uid)
    with pytest.raises(UserError, match="Владелец входит паролем программы"):
        users.set_domain_login(conn, owner)
    # Сброс пароля переводит на пароль программы — и обратно.
    users.reset_password(conn, uid, "Temp-pass-1")
    assert users.get_user(conn, uid)["auth_kind"] == "local"
    assert users.authenticate(conn, "dkeller", "Temp-pass-1", addr="10.0.0.1")["must_change_password"]
    users.set_domain_login(conn, uid)
    u = users.get_user(conn, uid)
    assert u["auth_kind"] == "domain" and not u["has_password"]


def test_api_domain_settings_and_user_wait_for_owner(conn, ad):
    with TestClient(create_app(TEST_DSN)) as owner, TestClient(create_app(TEST_DSN)) as admin, \
            TestClient(create_app(TEST_DSN)) as dk:
        owner.post("/api/auth/setup", json={"login": "owner", "full_name": "Clara Dubois", "password": PWD})
        roles = {r["code"]: r["id"] for r in owner.get("/api/roles").json()}
        owner.post("/api/users", json={"login": "itadmin", "full_name": "Ivo Admin", "password": "Temp-pass-1",
                                       "roles": [roles["admin"]]})
        admin.post("/api/auth/login", json={"login": "itadmin", "password": "Temp-pass-1"})
        admin.post("/api/auth/password", json={"old_password": "Temp-pass-1", "new_password": PWD})

        bad = admin.put("/api/domain-settings", json={**CORP, "url": "ldap://dc.keller.local"})
        assert bad.status_code == 400 and "открытым" in bad.json()["message"]
        r = admin.put("/api/domain-settings", json=CORP)
        assert r.status_code == 202  # адрес контроллера меняет только владелец
        assert owner.get("/api/domain-settings").json() is None
        change = owner.get("/api/approvals").json()[0]
        assert change["kind"] == "domain_settings"
        assert owner.post(f"/api/approvals/{change['id']}/approve").status_code == 200
        assert owner.get("/api/domain-settings").json()["url"] == CORP["url"]

        assert owner.post("/api/users", json={"login": "x", "full_name": "X"}).status_code == 400
        u = admin.post("/api/users", json={"login": "dkeller", "full_name": "Daniel Keller", "domain": True,
                                           "roles": [roles["sales"]]})
        assert u.status_code == 201 and u.json()["auth_kind"] == "domain"
        r = dk.post("/api/auth/login", json={"login": "dkeller", "password": "Win-pass-1"})
        assert r.status_code == 200 and dk.get("/api/auth/state").json()["user"]["login"] == "dkeller"
        r = dk.post("/api/auth/password", json={"old_password": "Win-pass-1", "new_password": "New-pass-12"})
        assert r.status_code == 400 and "Windows" in r.json()["message"]

        hist = owner.get("/api/history").json()
        assert any(e["event"] == "domain_settings_changed" for e in hist)
