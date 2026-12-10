"""Вход по паролю домена Windows (Active Directory) — позиция 4, шаг 9 (Андрей 10.12.2026).

Как работает: у пользователя с видом входа «домен» пароля программы нет. При входе программа
проверяет логин и пароль у контроллера домена (LDAP bind под именем логин@суффикс). Отключённую
в домене учётную запись контроллер не пускает — уволенный теряет доступ и к программе.

Безопасность:
- только защищённое соединение (ldaps:// или ldap:// со StartTLS) — иначе пароль шёл бы открытым;
- адрес контроллера меняется только с подтверждением владельца: подменив его, можно было бы
  «войти» под любым доменным пользователем;
- владелец всегда входит паролем программы: при недоступном домене в программу всё равно можно войти.
Проверено только на тестовой замене контроллера; на настоящем домене — у первого клиента с доменом.
"""
from .errors import AccountingError

TIMEOUT = 5  # с — ожидание ответа контроллера


class DomainError(AccountingError):
    """Ошибка настройки или проверки входа через домен."""


def get_settings(conn) -> dict | None:
    rows = {r["key"]: r["value"] for r in conn.execute(
        "SELECT key, value FROM settings WHERE key IN ('domain.url', 'domain.upn_suffix', 'domain.starttls')").fetchall()}
    if "domain.url" not in rows:
        return None
    return {"url": rows["domain.url"], "upn_suffix": rows["domain.upn_suffix"],
            "starttls": rows.get("domain.starttls") == "1"}


def validate(url: str, upn_suffix: str, starttls: bool) -> dict:
    url, suffix = (url or "").strip(), (upn_suffix or "").strip().lstrip("@")
    if not url.startswith(("ldaps://", "ldap://")):
        raise DomainError("Адрес контроллера домена — вида ldaps://dc.company.local")
    if url.startswith("ldap://") and not starttls:
        raise DomainError("Без защищённого соединения пароль пошёл бы по сети открытым: используйте "
                          "ldaps://… или включите StartTLS")
    if not suffix or "." not in suffix:
        raise DomainError("Укажите домен для имён пользователей, например company.local")
    return {"url": url, "upn_suffix": suffix, "starttls": bool(starttls)}


def set_settings(conn, settings: dict | None) -> None:
    """Сохраняет настройки (None — отключить вход через домен). Проверять заранее через validate."""
    with conn.transaction():
        conn.execute("DELETE FROM settings WHERE key LIKE 'domain.%'")
        if settings:
            for k, v in (("domain.url", settings["url"]), ("domain.upn_suffix", settings["upn_suffix"]),
                         ("domain.starttls", "1" if settings["starttls"] else "0")):
                conn.execute("INSERT INTO settings (key, value) VALUES (%s, %s)", (k, v))


def _bind(url: str, user: str, password: str, starttls: bool) -> bool:
    """Проверка пароля у контроллера домена. В тестах подменяется."""
    import ssl

    from ldap3 import Connection, Server, Tls
    from ldap3.core.exceptions import LDAPException
    tls = Tls(validate=ssl.CERT_REQUIRED)
    server = Server(url, use_ssl=url.startswith("ldaps://"), tls=tls, connect_timeout=TIMEOUT)
    try:
        conn = Connection(server, user=user, password=password, receive_timeout=TIMEOUT, raise_exceptions=False)
        if starttls:
            conn.open()
            conn.start_tls()
        ok = conn.bind()
        conn.unbind()
        return bool(ok)
    except LDAPException as e:
        raise DomainError(f"Контроллер домена недоступен: {e}. Обратитесь к администратору") from None


def check_password(conn, login: str, password: str) -> bool:
    settings = get_settings(conn)
    if settings is None:
        raise DomainError("Вход через домен не настроен. Обратитесь к администратору")
    if not password:
        return False  # пустой пароль: часть контроллеров считает это «анонимным» входом и пускает
    return _bind(settings["url"], f"{login}@{settings['upn_suffix']}", password, settings["starttls"])
