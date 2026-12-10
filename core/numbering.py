"""Нумерация документов и префиксы.

Правила (утверждены Андреем 08.12.2026, см. docs/decisions.md):
- номер = префикс организации-префикс вида-год-порядковый номер, например КЛ-ПН-2026-000015;
  нумерация отдельная для каждого префикса и начинается заново каждый год (год четырьмя
  цифрами и новый номер при переносе в другой год — Андрей 10.12.2026);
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
        "currency": "UAH",  # основная (национальная) валюта учёта
        # Начальные ставки НДС; первая — по умолчанию. Источник: ПКУ, ставки 2026 г.
        "vat_rates": [
            {"name": "20%", "percent": 20}, {"name": "14%", "percent": 14},
            {"name": "7%", "percent": 7}, {"name": "0%", "percent": 0},
            {"name": "Не облагается", "kind": "exempt"}, {"name": "Без НДС", "kind": "not_payer"},
        ],
        # Заглавные буквы украинского алфавита (без Ь — в префиксах не используется).
        "alphabet": "АБВГҐДЕЄЖЗИІЇЙКЛМНОПРСТУФХЦЧШЩЮЯ",
        # ПН — прибуткова накладна, ВН — видаткова накладна, ОП — оприходування, СП — списання.
        "doc_prefixes": {"purchase": "ПН", "sale": "ВН", "receipt": "ОП", "issue": "СП",
                         "revaluation": "ПЦ"},  # ПЦ — переоцінка (подтверждено Андреем 10.12.2026)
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


def next_number(conn, doc_type: str, org_prefix: str, year: int) -> str:
    """Следующий номер документа вида doc_type организации с префиксом org_prefix за год year.

    Вызывать внутри транзакции создания документа. Пример: КЛ-ПН-2026-000015.
    Счётчик хранится в document_number_counter; строка счётчика блокируется до конца
    транзакции, поэтому два пользователя не получат один номер.
    """
    prefix = f"{org_prefix}-{doc_prefix(conn, doc_type)}-{year:04d}"
    row = conn.execute(
        "UPDATE document_number_counter SET last = last + 1 WHERE prefix = %s RETURNING last",
        (prefix,),
    ).fetchone()
    if row is None:
        # Первый документ с этим префиксом: начинаем с максимального уже существующего
        # номера (например, после переноса документов из другой программы).
        conn.execute("SELECT pg_advisory_xact_lock(2, hashtext(%s))", (prefix,))
        row = conn.execute(
            """
            INSERT INTO document_number_counter (prefix, last)
            SELECT %s, coalesce(max(substring(number FROM %s)::bigint), 0) + 1 FROM document
            WHERE number ~ %s
            ON CONFLICT (prefix) DO UPDATE SET last = document_number_counter.last + 1
            RETURNING last
            """,
            (prefix, f"^{prefix}-([0-9]{{1,18}})$", f"^{prefix}-[0-9]{{1,18}}$"),
        ).fetchone()
    return format_number(prefix, row["last"])


def register_number(conn, number: str) -> None:
    """Учитывает явно заданный номер (перенос из другой программы), чтобы автонумерация
    продолжилась после него: после КЛ-ПН-2026-000120 следующий будет КЛ-ПН-2026-000121."""
    prefix, _, digits = number.rpartition("-")
    if not prefix or not digits.isdigit() or len(digits) > 18:
        return
    conn.execute(
        "UPDATE document_number_counter SET last = greatest(last, %s) WHERE prefix = %s",
        (int(digits), prefix),
    )
