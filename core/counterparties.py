"""Справочник «Контрагенты» — поставщики и покупатели.

Один справочник для всех ролей: одна и та же фирма может быть и поставщиком, и покупателем.
Код контрагента (Украина):
- ЄДРПОУ — 8 цифр, у юридических лиц;
- РНОКПП (ІПН) — 10 цифр, у ФОП и физических лиц.
Код необязателен, но если указан — проверяется контрольная цифра.

Повторный код (решение Андрея 08.12.2026): не запрещён, но требует подтверждения.
Без подтверждения ядро бросает DuplicateCodeError со списком контрагентов, у которых
этот код уже есть; интерфейс спрашивает «Всё равно создать?» и повторяет запрос
с allow_duplicate_code=True. Законный пример: один человек как ФОП и как физлицо.
"""
import psycopg

from . import numbering
from .errors import AccountingError


class CounterpartyError(AccountingError):
    """Ошибка в данных контрагента."""


class DuplicateCodeError(CounterpartyError):
    """Код уже есть у других контрагентов; нужно подтверждение пользователя."""

    def __init__(self, code: str, existing: list[dict]):
        self.code, self.existing = code, existing
        names = ", ".join(f"«{e['name']}»" for e in existing)
        super().__init__(f"Код {code} уже есть у контрагента {names}. Всё равно сохранить?")


# --- Проверка кодов (Украина) ---------------------------------------------------------

def edrpou_check_digit(first7: str) -> int:
    """Контрольная цифра кода ЄДРПОУ по первым 7 цифрам."""
    weights = [7, 1, 2, 3, 4, 5, 6] if first7[0] in "345" else [1, 2, 3, 4, 5, 6, 7]
    total = sum(w * int(d) for w, d in zip(weights, first7))
    if total % 11 < 10:
        return total % 11
    total = sum((w + 2) * int(d) for w, d in zip(weights, first7))
    return total % 11 % 10


def rnokpp_check_digit(first9: str) -> int:
    """Контрольная цифра РНОКПП (ІПН) по первым 9 цифрам."""
    weights = (-1, 5, 7, 9, 4, 6, 10, 5, 7)
    return sum(w * int(d) for w, d in zip(weights, first9)) % 11 % 10


def validate_code(conn, code: str | None) -> str | None:
    """Проверяет код контрагента по правилам страны установки. Пусто — None."""
    value = (code or "").strip().replace(" ", "")
    if not value:
        return None
    if numbering.country(conn) != "UA":
        raise CounterpartyError("Проверка кодов контрагентов для этой страны пока не настроена")
    if not value.isdigit() or len(value) not in (8, 10):
        raise CounterpartyError("Код должен состоять из 8 цифр (ЄДРПОУ) или 10 цифр (РНОКПП)")
    if len(value) == 8 and edrpou_check_digit(value[:7]) != int(value[7]):
        raise CounterpartyError(f"Код ЄДРПОУ {value} не прошёл проверку контрольной цифры — проверьте опечатку")
    if len(value) == 10 and rnokpp_check_digit(value[:9]) != int(value[9]):
        raise CounterpartyError(f"Код РНОКПП {value} не прошёл проверку контрольной цифры — проверьте опечатку")
    return value


# --- Справочник -------------------------------------------------------------------------

def create_counterparty(conn: psycopg.Connection, name: str, code: str | None = None,
                        allow_duplicate_code: bool = False) -> int:
    name, code = _clean_name(name), validate_code(conn, code)
    with conn.transaction():
        _check_duplicate(conn, code, None, allow_duplicate_code)
        return conn.execute(
            "INSERT INTO catalog_counterparty (name, code) VALUES (%s, %s) RETURNING id", (name, code)
        ).fetchone()["id"]


def update_counterparty(conn, counterparty_id: int, name: str, code: str | None,
                        allow_duplicate_code: bool = False) -> None:
    name, code = _clean_name(name), validate_code(conn, code)
    with conn.transaction():
        _check_duplicate(conn, code, counterparty_id, allow_duplicate_code)
        cur = conn.execute("UPDATE catalog_counterparty SET name = %s, code = %s WHERE id = %s",
                           (name, code, counterparty_id))
        if cur.rowcount == 0:
            raise CounterpartyError(f"Контрагент {counterparty_id} не найден")


def find_by_code(conn, code: str, exclude_id: int | None = None) -> list[dict]:
    return conn.execute(
        "SELECT id, name, code FROM catalog_counterparty WHERE code = %s AND id IS DISTINCT FROM %s "
        "ORDER BY name",
        (code, exclude_id),
    ).fetchall()


def list_counterparties(conn) -> list[dict]:
    return conn.execute("SELECT id, name, code FROM catalog_counterparty ORDER BY name").fetchall()


def get_counterparty(conn, counterparty_id: int) -> dict:
    row = conn.execute("SELECT id, name, code FROM catalog_counterparty WHERE id = %s",
                       (counterparty_id,)).fetchone()
    if row is None:
        raise CounterpartyError(f"Контрагент {counterparty_id} не найден")
    return row


def _clean_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise CounterpartyError("Наименование контрагента обязательно")
    return name


def _check_duplicate(conn, code: str | None, own_id: int | None, allowed: bool) -> None:
    if code is None:
        return
    # Двое одновременно вводят один код без подтверждения — второй увидит первого.
    conn.execute("SELECT pg_advisory_xact_lock(3, hashtext(%s))", (code,))
    existing = find_by_code(conn, code, own_id)
    if existing and not allowed:
        raise DuplicateCodeError(code, existing)
