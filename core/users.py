"""Пользователи и вход (позиция 4, шаг 1).

Правила (Андрей 10.12.2026, см. docs/decisions.md):
- у каждого свой логин и пароль; забытый пароль сбрасывает администратор, после сброса
  пользователь при входе обязан сменить пароль;
- пароли хранятся только в виде хеша (scrypt со своей «солью» у каждого пароля);
- после неудачной попытки с компьютера следующая попытка с него возможна через растущую паузу
  (1, 2, 4… с, до 5 мин); вход того же логина с другого компьютера не мешается; много ошибок по
  одному логину с разных адресов — мягкое замедление логина (до 1 мин) и событие для владельца
  (Андрей 10.12.2026, вместо блокировки логина, которой можно было запереть чужую учётку);
- заблокированный пользователь войти не может, его открытые сеансы закрываются;
- права пользователя — по ролям и личным исключениям (core/rights.py); последнего, кто может
  управлять пользователями, нельзя заблокировать или лишить этого права;
- первый пользователь (созданный при первом запуске) получает роли «Администратор» и
  «Главный бухгалтер», чтобы сразу мог и настроить программу, и вести учёт;
- режим разработки: вход без пароля под администратором (включается только при запуске
  на этом компьютере, см. api/__main__.py).
"""
import hashlib
import math
import hmac
import secrets
from datetime import date, datetime, timedelta, timezone

from . import rights as rights_
from .errors import AccountingError

MIN_PASSWORD = 8
ADDR_MAX_DELAY = 300      # с — наибольшая пауза для адреса компьютера
LOGIN_SLOW_AFTER = 10     # ошибок по логину (с любых адресов), после которых логин замедляется
LOGIN_MAX_DELAY = 60      # с — наибольшая пауза для логина
FAILURE_WINDOW = timedelta(hours=1)  # ошибки старше часа не считаются
IDLE_HOURS = 12  # сеанс без действий закрывается через 12 часов

_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}


class UserError(AccountingError):
    """Ошибка в данных пользователя."""


class AuthError(AccountingError):
    """Вход не выполнен. Сообщение не говорит, что именно неверно: логин или пароль."""


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **_SCRYPT)
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        _, n, r, p, salt, digest = stored.split("$")
        got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), dklen=32,
                             n=int(n), r=int(r), p=int(p))
    except ValueError:
        return False
    return hmac.compare_digest(got.hex(), digest)


def _validate_password(password: str, login: str) -> None:
    if len(password or "") < MIN_PASSWORD:
        raise UserError(f"Пароль должен быть не короче {MIN_PASSWORD} символов")
    if password.strip().lower() == login.strip().lower():
        raise UserError("Пароль не должен совпадать с логином")


def _clean_login(login: str) -> str:
    value = (login or "").strip()
    if not value:
        raise UserError("Укажите логин")
    if any(ch.isspace() for ch in value):
        raise UserError("В логине не должно быть пробелов")
    return value


_FIELDS = "id, login, full_name, blocked, is_owner, auth_kind, must_change_password, valid_until, created_at, last_login, " \
          "password_hash IS NOT NULL AS has_password"


def _with_access(conn, row: dict) -> dict:
    row["roles"] = rights_.user_roles(conn, row["id"])
    row["overrides"] = rights_.user_overrides(conn, row["id"])
    scope = rights_.user_scope(conn, row["id"])
    row["organizations"] = sorted(scope["organizations"] or [])
    row["warehouses"] = sorted(scope["warehouses"] or [])
    return row


def list_users(conn) -> list[dict]:
    return [_with_access(conn, r) for r in
            conn.execute(f"SELECT {_FIELDS} FROM app_user ORDER BY lower(full_name), id").fetchall()]


def get_user(conn, user_id: int) -> dict:
    row = conn.execute(f"SELECT {_FIELDS} FROM app_user WHERE id = %s", (user_id,)).fetchone()
    if row is None:
        raise UserError(f"Пользователь {user_id} не найден")
    return _with_access(conn, row)


def has_users(conn) -> bool:
    return conn.execute("SELECT EXISTS (SELECT 1 FROM app_user) AS e").fetchone()["e"]


def create_user(conn, login: str, full_name: str, password: str | None, *, roles: list[int] | None = None,
                must_change_password: bool = True, domain: bool = False) -> int:
    """Новый пользователь. Пароль, выданный администратором, по умолчанию нужно сменить при входе."""
    login = _clean_login(login)
    full_name = (full_name or "").strip()
    if not full_name:
        raise UserError("Укажите имя пользователя")
    if domain:
        password = None  # пароль проверяет контроллер домена
    elif password is not None:
        _validate_password(password, login)
    with conn.transaction():
        if conn.execute("SELECT 1 FROM app_user WHERE lower(login) = lower(%s)", (login,)).fetchone():
            raise UserError(f"Логин «{login}» уже занят")
        uid = conn.execute(
            "INSERT INTO app_user (login, full_name, password_hash, must_change_password, auth_kind) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (login, full_name, hash_password(password) if password else None,
             must_change_password and password is not None, "domain" if domain else "local"),
        ).fetchone()["id"]
        if roles:
            rights_.set_user_access(conn, uid, roles=roles)
        return uid


def _first_user_roles(conn) -> list[int]:
    return [rights_.role_id(conn, "admin"), rights_.role_id(conn, "chief_accountant")]


def setup_first_admin(conn, login: str, full_name: str, password: str) -> int:
    """Первый запуск: создаёт администратора. Возможно, только пока пользователей нет."""
    with conn.transaction():
        conn.execute("LOCK TABLE app_user IN EXCLUSIVE MODE")
        if has_users(conn):
            raise UserError("Администратор уже создан. Войдите под своим логином")
        if password is None:
            raise UserError("Укажите пароль")
        uid = create_user(conn, login, full_name, password, roles=_first_user_roles(conn),
                          must_change_password=False)
        # Первый пользователь — владелец (Андрей 10.12.2026).
        conn.execute("UPDATE app_user SET last_login = now(), is_owner = true WHERE id = %s", (uid,))
        return uid


_KEEP = object()


def update_user(conn, user_id: int, *, full_name: str | None = None, blocked: bool | None = None,
                valid_until=_KEEP) -> None:
    """valid_until — дата, до которой включительно действует доступ (None — бессрочно)."""
    with conn.transaction():
        had_manager = rights_.lock_access_changes(conn)
        get_user(conn, user_id)
        if full_name is not None:
            if not full_name.strip():
                raise UserError("Укажите имя пользователя")
            conn.execute("UPDATE app_user SET full_name = %s WHERE id = %s", (full_name.strip(), user_id))
        if blocked and get_user(conn, user_id)["is_owner"]:
            raise UserError("Владельца заблокировать нельзя. Сначала владелец передаёт это звание другому")
        if valid_until is not _KEEP:
            if valid_until is not None:
                if get_user(conn, user_id)["is_owner"]:
                    raise UserError("У владельца не может быть срока доступа: подтверждать изменения будет некому")
                if valid_until < date.today():
                    raise UserError("Срок доступа уже прошёл. Чтобы закрыть доступ сейчас, заблокируйте пользователя")
            conn.execute("UPDATE app_user SET valid_until = %s WHERE id = %s", (valid_until, user_id))
        if blocked is not None:
            conn.execute("UPDATE app_user SET blocked = %s WHERE id = %s", (blocked, user_id))
            if blocked:
                rights_.check_manager_left(conn, had_manager)
                conn.execute("DELETE FROM user_session WHERE user_id = %s", (user_id,))


def check_new_password(conn, user_id: int, password: str) -> str:
    """Проверяет пароль для сброса и возвращает его хеш (пароль нигде не хранится)."""
    _validate_password(password, get_user(conn, user_id)["login"])
    return hash_password(password)


def reset_password(conn, user_id: int, password: str | None = None, *, password_hash: str | None = None) -> None:
    """Администратор задаёт новый пароль; при входе пользователь обязан его сменить.
    password_hash — уже проверенный пароль (после подтверждения владельцем)."""
    with conn.transaction():
        if password_hash is None:
            password_hash = check_new_password(conn, user_id, password)
        # Доменный пользователь при сбросе переходит на пароль программы.
        conn.execute("UPDATE app_user SET password_hash = %s, must_change_password = true, auth_kind = 'local' "
                     "WHERE id = %s", (password_hash, user_id))
        conn.execute("DELETE FROM login_throttle WHERE key = %s",
                     (_login_key(get_user(conn, user_id)["login"]),))
        conn.execute("DELETE FROM user_session WHERE user_id = %s", (user_id,))


def change_own_password(conn, user_id: int, old_password: str, new_password: str) -> None:
    with conn.transaction():
        row = conn.execute("SELECT login, password_hash, auth_kind FROM app_user WHERE id = %s FOR UPDATE",
                           (user_id,)).fetchone()
        if row["auth_kind"] == "domain":
            raise UserError("Вы входите паролем Windows: он меняется в Windows (Ctrl+Alt+Del → «Сменить пароль»)")
        if row["password_hash"] and not check_password(old_password or "", row["password_hash"]):
            raise UserError("Текущий пароль указан неверно")
        _validate_password(new_password, row["login"])
        if check_password(new_password, row["password_hash"]):
            raise UserError("Новый пароль должен отличаться от текущего")
        conn.execute("UPDATE app_user SET password_hash = %s, must_change_password = false WHERE id = %s",
                     (hash_password(new_password), user_id))


def set_domain_login(conn, user_id: int) -> None:
    """Переводит пользователя на вход паролем домена Windows: пароль программы удаляется."""
    with conn.transaction():
        target = get_user(conn, user_id)
        if target["is_owner"]:
            raise UserError("Владелец входит паролем программы, чтобы войти и при недоступном домене")
        conn.execute("UPDATE app_user SET auth_kind = 'domain', password_hash = NULL, must_change_password = false "
                     "WHERE id = %s", (user_id,))
        conn.execute("DELETE FROM user_session WHERE user_id = %s", (user_id,))


def _login_key(login: str) -> str:
    return "login:" + (login or "").strip().lower()


def _wait(conn, key: str, now: datetime) -> int:
    """Сколько секунд ещё ждать по ключу (0 — можно)."""
    row = conn.execute("SELECT next_allowed FROM login_throttle WHERE key = %s FOR UPDATE", (key,)).fetchone()
    if row is None or row["next_allowed"] <= now:
        return 0
    return math.ceil((row["next_allowed"] - now).total_seconds())


def _fail(conn, key: str, now: datetime, delay) -> int:
    """Учитывает неудачу; возвращает новое число неудач подряд."""
    row = conn.execute("SELECT failures, last_failure FROM login_throttle WHERE key = %s", (key,)).fetchone()
    failures = 1 if row is None or now - row["last_failure"] > FAILURE_WINDOW else row["failures"] + 1
    conn.execute(
        "INSERT INTO login_throttle (key, failures, last_failure, next_allowed) VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (key) DO UPDATE SET failures = EXCLUDED.failures, last_failure = EXCLUDED.last_failure, "
        "next_allowed = EXCLUDED.next_allowed",
        (key, failures, now, now + timedelta(seconds=delay(failures))))
    return failures


def authenticate(conn, login: str, password: str, now: datetime | None = None, addr: str | None = None) -> dict:
    """Проверяет логин и пароль. Возвращает пользователя или AuthError.

    addr — адрес компьютера, с которого входят (для паузы после ошибок)."""
    from . import audit
    now = now or datetime.now(timezone.utc)
    login = (login or "").strip()
    addr_key, login_key = "addr:" + (addr or "unknown"), _login_key(login)
    wrong = AuthError("Неверный логин или пароль")
    with conn.transaction():
        wait = max(_wait(conn, addr_key, now), _wait(conn, login_key, now))
        if wait:
            # Пароль даже не проверяется: подбор упирается во время.
            raise AuthError(f"Слишком много неудачных попыток. Повторите через {wait} с")
        row = conn.execute("SELECT * FROM app_user WHERE lower(login) = lower(%s) FOR UPDATE", (login,)).fetchone()
        if row is not None and row["auth_kind"] == "domain":
            from . import domain
            ok = domain.check_password(conn, row["login"], password or "")
        else:
            ok = check_password(password or "", row["password_hash"] if row else hash_password("x"))
        if row is None or not ok:
            _fail(conn, addr_key, now, lambda f: min(2 ** (f - 1), ADDR_MAX_DELAY))
            n = _fail(conn, login_key, now,
                      lambda f: 0 if f < LOGIN_SLOW_AFTER else min(2 ** (f - LOGIN_SLOW_AFTER), LOGIN_MAX_DELAY))
            if n == LOGIN_SLOW_AFTER:
                # Сигнал владельцу: логин подбирают (возможно, с разных компьютеров).
                audit.record(conn, audit.Actor(None, None, addr), "login_slowed", object_kind="user",
                             object_id=row["id"] if row else None, object_name=row["full_name"] if row else None,
                             details={"login": login, "failures": n})
        elif row["blocked"]:
            raise AuthError("Пользователь заблокирован. Обратитесь к администратору")
        elif row["valid_until"] is not None and row["valid_until"] < now.date():
            raise AuthError(f"Срок доступа закончился {row['valid_until']:%d.%m.%Y}. Обратитесь к администратору")
        else:
            conn.execute("DELETE FROM login_throttle WHERE key IN (%s, %s)", (addr_key, login_key))
            conn.execute("UPDATE app_user SET last_login = %s WHERE id = %s", (now, row["id"]))
    if row is None or not ok:
        raise wrong
    return get_user(conn, row["id"])


def _token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def create_session(conn, user_id: int) -> str:
    """Открывает сеанс; возвращает ключ сеанса (хранится у браузера, в базе — только хеш)."""
    token = secrets.token_urlsafe(32)
    conn.execute("DELETE FROM user_session WHERE last_seen < now() - make_interval(hours => %s)", (IDLE_HOURS,))
    conn.execute("INSERT INTO user_session (token_hash, user_id) VALUES (%s, %s)", (_token_hash(token), user_id))
    return token


def session_user(conn, token: str | None) -> dict | None:
    """Пользователь сеанса или None (нет сеанса, истёк, пользователь заблокирован)."""
    if not token:
        return None
    row = conn.execute(
        "UPDATE user_session s SET last_seen = now() FROM app_user u "
        "WHERE s.token_hash = %s AND u.id = s.user_id AND NOT u.blocked "
        "AND (u.valid_until IS NULL OR u.valid_until >= current_date) "
        "AND s.last_seen > now() - make_interval(hours => %s) RETURNING s.user_id, s.view_as",
        (_token_hash(token), IDLE_HOURS)).fetchone()
    if row is None:
        return None
    user = get_user(conn, row["user_id"])
    user["view_as"] = row["view_as"]
    return user


def set_view_as(conn, token: str, target_id: int | None) -> None:
    """Включает (target_id) или выключает (None) просмотр «глазами пользователя» в этом сеансе."""
    if target_id is not None:
        target = get_user(conn, target_id)
        if target["blocked"]:
            raise UserError("Пользователь заблокирован: смотреть его глазами незачем")
    conn.execute("UPDATE user_session SET view_as = %s WHERE token_hash = %s", (target_id, _token_hash(token)))


def end_session(conn, token: str | None) -> None:
    if token:
        conn.execute("DELETE FROM user_session WHERE token_hash = %s", (_token_hash(token),))


def dev_user(conn) -> dict:
    """Режим разработки: первый действующий пользователь, который может управлять пользователями;
    если пользователей нет — создаётся «Администратор» без пароля (пароль можно задать позже)."""
    with conn.transaction():
        conn.execute("LOCK TABLE app_user IN EXCLUSIVE MODE")
        uid = next((r["id"] for r in conn.execute(
            "SELECT id FROM app_user WHERE NOT blocked ORDER BY id").fetchall()
            if rights_.can_manage_users(conn, r["id"])), None)
        if uid is None:
            if has_users(conn):
                raise AuthError("Нет действующего пользователя с правом управлять пользователями")
            uid = create_user(conn, "admin", "Администратор", None, roles=_first_user_roles(conn))
            conn.execute("UPDATE app_user SET is_owner = true WHERE id = %s", (uid,))
    return get_user(conn, uid)


def owner_id(conn) -> int | None:
    row = conn.execute("SELECT id FROM app_user WHERE is_owner").fetchone()
    return row["id"] if row else None


def transfer_owner(conn, from_id: int, to_id: int) -> None:
    """Владелец передаёт звание другому действующему пользователю."""
    with conn.transaction():
        if owner_id(conn) != from_id:
            raise UserError("Передать звание владельца может только сам владелец")
        target = get_user(conn, to_id)
        if target["blocked"]:
            raise UserError("Нельзя сделать владельцем заблокированного пользователя")
        if target["auth_kind"] != "local":
            raise UserError("Владелец входит паролем программы (чтобы войти и при недоступном домене): "
                            "сначала задайте пользователю пароль программы")
        conn.execute("UPDATE app_user SET is_owner = false WHERE id = %s", (from_id,))
        conn.execute("UPDATE app_user SET is_owner = true WHERE id = %s", (to_id,))
