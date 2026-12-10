"""Ставки НДС.

Ставки хранятся в справочнике, а не в коде: закон меняется. У ставки есть срок действия
(действует с / по) — новую ставку заводят новой строкой, старой ставят дату окончания.
Начальный набор ставок задаётся страной установки при создании базы.

Виды ставок:
- rate — процент (20%, 14%, 7%, 0%);
- exempt — «Не облагается» (операция освобождена от НДС);
- not_payer — «Без НДС» (продавец не плательщик НДС).
"""
from datetime import date
from decimal import Decimal

from .errors import AccountingError

KINDS = {"rate": "Ставка", "exempt": "Не облагается", "not_payer": "Без НДС"}


class VatError(AccountingError):
    """Ошибка в ставках НДС."""


def setup_country_rates(conn, rates: list[dict]) -> None:
    """Начальные ставки страны при создании базы. Первая ставка — ставка по умолчанию."""
    for i, r in enumerate(rates):
        conn.execute(
            "INSERT INTO catalog_vat_rate (name, kind, percent, is_default) VALUES (%s, %s, %s, %s)",
            (r["name"], r.get("kind", "rate"), r.get("percent"), i == 0))


def create_rate(conn, name: str, kind: str = "rate", percent=None,
                active_from: date | None = None, active_to: date | None = None) -> int:
    name, percent = _check(name, kind, percent, active_from, active_to)
    return conn.execute(
        "INSERT INTO catalog_vat_rate (name, kind, percent, active_from, active_to) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id", (name, kind, percent, active_from, active_to)).fetchone()["id"]


def update_rate(conn, rate_id: int, name: str, active_from: date | None, active_to: date | None) -> None:
    """Меняются наименование и срок действия. Процент и вид не меняются: от них зависят суммы
    уже записанных документов. Новый процент — новая ставка."""
    cur = get_rate(conn, rate_id)
    name, _ = _check(name, cur["kind"], cur["percent"], active_from, active_to)
    conn.execute("UPDATE catalog_vat_rate SET name = %s, active_from = %s, active_to = %s WHERE id = %s",
                 (name, active_from, active_to, rate_id))


def set_default(conn, rate_id: int) -> None:
    """Ставка по умолчанию — для товаров, у которых своя ставка не указана."""
    get_rate(conn, rate_id)
    with conn.transaction():
        conn.execute("UPDATE catalog_vat_rate SET is_default = false WHERE is_default")
        conn.execute("UPDATE catalog_vat_rate SET is_default = true WHERE id = %s", (rate_id,))


def _check(name, kind, percent, active_from, active_to):
    name = (name or "").strip()
    if not name:
        raise VatError("Укажите наименование ставки")
    if kind not in KINDS:
        raise VatError(f"Неизвестный вид ставки: {kind}")
    if kind == "rate":
        if percent is None:
            raise VatError("Укажите процент ставки")
        percent = Decimal(str(percent))
        if not 0 <= percent < 100:
            raise VatError("Процент ставки — от 0 до 100")
    elif percent is not None:
        raise VatError(f"У вида «{KINDS[kind]}» процента нет")
    if active_from and active_to and active_to < active_from:
        raise VatError("Дата окончания действия раньше даты начала")
    return name, percent


_SELECT = ("SELECT id, name, kind, percent, active_from, active_to, is_default, deletion_mark "
           "FROM catalog_vat_rate")


def get_rate(conn, rate_id: int) -> dict:
    row = conn.execute(_SELECT + " WHERE id = %s", (rate_id,)).fetchone()
    if row is None:
        raise VatError(f"Ставка НДС {rate_id} не найдена")
    return row


def list_rates(conn) -> list[dict]:
    return conn.execute(_SELECT + " ORDER BY kind, percent DESC NULLS LAST, name").fetchall()


def default_rate(conn) -> dict | None:
    return conn.execute(_SELECT + " WHERE is_default").fetchone()


def not_payer_rate(conn) -> dict | None:
    """Ставка «Без НДС» — для продаж организации, которая не плательщик НДС."""
    return conn.execute(_SELECT + " WHERE kind = 'not_payer' AND NOT deletion_mark ORDER BY id LIMIT 1").fetchone()


def check_usable(rate: dict, on: date, check_mark: bool = True) -> None:
    """Ставку можно применить в документе на эту дату.

    Пометка на удаление мешает только при новом выборе ставки (check_mark)."""
    if check_mark and rate["deletion_mark"]:
        raise VatError(f"Ставка НДС «{rate['name']}» помечена на удаление — выберите другую")
    if (rate["active_from"] and on < rate["active_from"]) or (rate["active_to"] and on > rate["active_to"]):
        raise VatError(f"Ставка НДС «{rate['name']}» не действует на {on:%d.%m.%Y}")
