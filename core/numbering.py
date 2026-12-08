"""Нумерация документов и префиксы.

Правила (утверждены Андреем 08.12.2026, см. docs/decisions.md):
- номер = [префикс организации-]префикс вида-порядковый номер, например ПР-000015
  (с организациями: КЛ-ПР-000015); нумерация отдельная для каждого префикса;
- префиксы видов документов фиксированы и задаются программой для страны установки;
- страна (и алфавит префиксов) выбирается один раз при создании базы;
- префикс — только 2–3 заглавные буквы алфавита страны, без цифр; буквы другого
  алфавита, похожие на разрешённые (латинская O и кириллическая О), не принимаются.
"""
import os

from .errors import AccountingError

DEFAULT_COUNTRY = "UA"

COUNTRIES = {
    "UA": {
        "name": "Україна",
        # Заглавные буквы украинского алфавита (без Ь — в префиксах не используется).
        "alphabet": "АБВГҐДЕЄЖЗИІЇЙКЛМНОПРСТУФХЦЧШЩЮЯ",
        "doc_prefixes": {"receipt": "ПР", "issue": "РС"},
    },
}

DIGITS = 6

# Похожие буквы латиницы и кириллицы — для понятного сообщения об ошибке.
_LATIN_LOOKALIKES = set("ABCEHIKMOPTXY")
_CYRILLIC_LOOKALIKES = set("АВСЕНІКМОРТХУ")


class NumberingError(AccountingError):
    """Ошибка нумерации или префикса."""


def country_from_env() -> str:
    return os.environ.get("ACCOUNTING_COUNTRY", DEFAULT_COUNTRY).upper()


def country(conn) -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = 'country'").fetchone()
    if row is None:
        raise NumberingError("В базе не задана страна установки")
    return row["value"]


def _config(code: str) -> dict:
    if code not in COUNTRIES:
        raise NumberingError(f"Страна «{code}» пока не настроена. Доступно: {', '.join(COUNTRIES)}")
    return COUNTRIES[code]


def validate_country(code: str) -> str:
    _config(code)
    return code


def alphabet(conn) -> str:
    return _config(country(conn))["alphabet"]


def doc_prefix(conn, doc_type: str) -> str:
    prefixes = _config(country(conn))["doc_prefixes"]
    if doc_type not in prefixes:
        raise NumberingError(f"Для вида документа «{doc_type}» не задан префикс")
    return prefixes[doc_type]


def validate_prefix(conn, prefix: str) -> str:
    """Проверяет префикс (например, организации). Возвращает его в заглавных буквах."""
    value = (prefix or "").strip().upper()
    alphabet = _config(country(conn))["alphabet"]
    if not 2 <= len(value) <= 3:
        raise NumberingError("Префикс должен состоять из 2–3 букв")
    for ch in value:
        if ch in alphabet:
            continue
        if ch.isdigit():
            raise NumberingError("В префиксе допускаются только буквы, цифры нельзя")
        cyrillic = alphabet[0] == "А"  # кириллическая А
        if (cyrillic and ch in _LATIN_LOOKALIKES) or (not cyrillic and ch in _CYRILLIC_LOOKALIKES):
            raise NumberingError(
                f"Буква «{ch}» из другого алфавита похожа на разрешённую: введите её с другой раскладкой")
        raise NumberingError(f"Буква «{ch}» не допускается: используйте алфавит страны установки")
    return value


def format_number(prefix: str, n: int) -> str:
    return f"{prefix}-{n:0{DIGITS}d}"


def next_number(conn, doc_type: str, org_prefix: str) -> str:
    """Следующий номер документа вида doc_type организации с префиксом org_prefix.

    Вызывать внутри транзакции создания документа. Пример: КЛ-ПР-000015.
    """
    prefix = f"{org_prefix}-{doc_prefix(conn, doc_type)}"
    # Блокировка на префикс: два пользователя не получат один номер.
    conn.execute("SELECT pg_advisory_xact_lock(2, hashtext(%s))", (prefix,))
    n = conn.execute(
        "SELECT coalesce(max(substring(number FROM %s)::bigint), 0) + 1 AS n FROM document "
        "WHERE doc_type = %s AND number ~ %s",
        (f"^{prefix}-([0-9]{{1,18}})$", doc_type, f"^{prefix}-[0-9]{{1,18}}$"),
    ).fetchone()["n"]
    return format_number(prefix, n)
