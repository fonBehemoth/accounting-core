"""Валюты и курсы.

Основная валюта учёта задаётся страной установки (Украина — гривна, Армения — драм...)
и выбирается один раз при создании базы. В остальном коде нет «гривны» — только
«основная валюта». Себестоимость и остатки всегда считаются в основной валюте.

Курс валюты — сколько единиц основной валюты стоят `multiplicity` единиц валюты.
Курс, введённый на дату, действует до следующей даты, на которую введён курс
(как в 1С: на выходные действует курс пятницы).
"""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import psycopg

from .errors import AccountingError

# ISO 4217: код -> (наименование, знаков после запятой). Для подсказки при добавлении валюты.
KNOWN = {
    "UAH": ("Украинская гривна", 2), "EUR": ("Евро", 2), "USD": ("Доллар США", 2),
    "GBP": ("Фунт стерлингов", 2), "PLN": ("Польский злотый", 2), "CHF": ("Швейцарский франк", 2),
    "CZK": ("Чешская крона", 2), "HUF": ("Венгерский форинт", 2), "RON": ("Румынский лей", 2),
    "BGN": ("Болгарский лев", 2), "SEK": ("Шведская крона", 2), "DKK": ("Датская крона", 2),
    "NOK": ("Норвежская крона", 2), "AMD": ("Армянский драм", 2), "AZN": ("Азербайджанский манат", 2),
    "GEL": ("Грузинский лари", 2), "MDL": ("Молдавский лей", 2), "KZT": ("Казахстанский тенге", 2),
    "TRY": ("Турецкая лира", 2), "CNY": ("Китайский юань", 2), "JPY": ("Японская иена", 0),
}


class CurrencyError(AccountingError):
    """Ошибка в валютах или курсах."""


# --- Основная валюта ------------------------------------------------------------------------

def setup_base_currency(conn, code: str) -> int:
    """Создаёт основную валюту при создании базы. Вызывается из db.create_schema / init_schema."""
    name, decimals = KNOWN.get(code, (code, 2))
    cur_id = conn.execute(
        "INSERT INTO catalog_currency (code, name, decimals) VALUES (%s, %s, %s) RETURNING id",
        (code, name, decimals)).fetchone()["id"]
    conn.execute("INSERT INTO settings (key, value) VALUES ('base_currency', %s)", (code,))
    return cur_id


def base_currency(conn) -> dict:
    row = conn.execute(
        "SELECT c.id, c.code, c.name, c.decimals FROM catalog_currency c "
        "JOIN settings s ON s.key = 'base_currency' AND s.value = c.code").fetchone()
    if row is None:
        raise CurrencyError("В базе не задана основная валюта")
    return row


# --- Справочник валют -----------------------------------------------------------------------

def _clean_code(code: str) -> str:
    value = (code or "").strip().upper()
    if len(value) != 3 or not value.isascii() or not value.isalpha():
        raise CurrencyError("Код валюты — три латинские буквы по ISO 4217, например EUR")
    return value


def create_currency(conn, code: str, name: str | None = None, decimals: int | None = None) -> int:
    """Добавляет валюту. Для известных кодов наименование и знаки подставляются сами."""
    code = _clean_code(code)
    known_name, known_decimals = KNOWN.get(code, (None, 2))
    name = (name or "").strip() or known_name
    if not name:
        raise CurrencyError(f"Укажите наименование валюты {code}")
    decimals = known_decimals if decimals is None else decimals
    if not 0 <= decimals <= 4:
        raise CurrencyError("Знаков после запятой — от 0 до 4")
    try:
        return conn.execute(
            "INSERT INTO catalog_currency (code, name, decimals) VALUES (%s, %s, %s) RETURNING id",
            (code, name, decimals)).fetchone()["id"]
    except psycopg.errors.UniqueViolation:
        raise CurrencyError(f"Валюта {code} уже есть") from None


def update_currency(conn, currency_id: int, name: str) -> None:
    """Меняется только наименование: код и знаки после запятой влияют на суммы документов."""
    name = (name or "").strip()
    if not name:
        raise CurrencyError("Укажите наименование валюты")
    if conn.execute("UPDATE catalog_currency SET name = %s WHERE id = %s",
                    (name, currency_id)).rowcount == 0:
        raise CurrencyError(f"Валюта {currency_id} не найдена")


def get_currency(conn, currency_id: int) -> dict:
    row = conn.execute(_SELECT + " WHERE c.id = %s", (currency_id,)).fetchone()
    if row is None:
        raise CurrencyError(f"Валюта {currency_id} не найдена")
    return row


def list_currencies(conn) -> list[dict]:
    """Валюты: сначала основная, затем по коду; с последним курсом."""
    return conn.execute(_SELECT + " ORDER BY is_base DESC, c.code").fetchall()


_SELECT = """
    SELECT c.id, c.code, c.name, c.decimals, c.deletion_mark,
           c.code = (SELECT value FROM settings WHERE key = 'base_currency') AS is_base,
           r.rate_date AS last_rate_date, r.rate AS last_rate, r.multiplicity AS last_multiplicity
    FROM catalog_currency c
    LEFT JOIN LATERAL (
        SELECT rate_date, rate, multiplicity FROM currency_rate
        WHERE currency_id = c.id ORDER BY rate_date DESC LIMIT 1) r ON true
"""


# --- Курсы ----------------------------------------------------------------------------------

def _check_not_base(conn, currency_id: int) -> dict:
    cur = get_currency(conn, currency_id)
    if cur["is_base"]:
        raise CurrencyError(f"{cur['code']} — основная валюта, её курс всегда 1")
    return cur


def set_rate(conn, currency_id: int, on: date, rate, multiplicity: int = 1) -> None:
    """Вводит или исправляет курс на дату."""
    _check_not_base(conn, currency_id)
    rate = Decimal(str(rate))
    if rate <= 0 or multiplicity <= 0:
        raise CurrencyError("Курс и кратность должны быть больше нуля")
    conn.execute(
        "INSERT INTO currency_rate (currency_id, rate_date, rate, multiplicity) VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (currency_id, rate_date) DO UPDATE SET rate = EXCLUDED.rate, multiplicity = EXCLUDED.multiplicity",
        (currency_id, on, rate, multiplicity))


def delete_rate(conn, currency_id: int, on: date) -> None:
    if conn.execute("DELETE FROM currency_rate WHERE currency_id = %s AND rate_date = %s",
                    (currency_id, on)).rowcount == 0:
        raise CurrencyError(f"Курса на {on:%d.%m.%Y} нет")


def list_rates(conn, currency_id: int, start: date | None = None, end: date | None = None) -> list[dict]:
    get_currency(conn, currency_id)
    return conn.execute(
        "SELECT rate_date, rate, multiplicity FROM currency_rate WHERE currency_id = %s "
        "AND (%s::date IS NULL OR rate_date >= %s) AND (%s::date IS NULL OR rate_date <= %s) "
        "ORDER BY rate_date DESC", (currency_id, start, start, end, end)).fetchall()


def rate_on(conn, currency_id: int, on: date) -> tuple[Decimal, int]:
    """Курс и кратность, действующие на дату. Для основной валюты — (1, 1)."""
    cur = get_currency(conn, currency_id)
    if cur["is_base"]:
        return Decimal(1), 1
    row = conn.execute(
        "SELECT rate, multiplicity FROM currency_rate WHERE currency_id = %s AND rate_date <= %s "
        "ORDER BY rate_date DESC LIMIT 1", (currency_id, on)).fetchone()
    if row is None:
        raise CurrencyError(f"Нет курса {cur['code']} на {on:%d.%m.%Y}: введите курс в справочнике «Валюты»")
    return row["rate"], row["multiplicity"]


def round_money(amount, decimals: int) -> Decimal:
    """Округление суммы до копеек (знаков валюты), половина — вверх, как в бухгалтерии."""
    return Decimal(amount).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)


def to_base(conn, amount, currency_id: int, on: date) -> Decimal:
    """Пересчитывает сумму в основную валюту по курсу на дату, с округлением до её копеек."""
    rate, multiplicity = rate_on(conn, currency_id, on)
    return round_money(Decimal(amount) * rate / multiplicity, base_currency(conn)["decimals"])
