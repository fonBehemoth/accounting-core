"""Справочник «Контрагенты» — поставщики и покупатели.

Один справочник для всех ролей: одна и та же фирма может быть и поставщиком, и покупателем.

Код контрагента обязателен (решение Андрея 08.12.2026). У контрагента есть страна регистрации
(по умолчанию — страна установки). Резидент Украины:
- ЄДРПОУ — 8 цифр, у юридических лиц;
- РНОКПП (ІПН) — 10 цифр, у ФОП и физических лиц;
проверяется контрольная цифра. Иностранец: налоговый номер своей страны (например, VAT-номер),
2–20 латинских букв и цифр, без проверки контрольной цифры.

Защита от дублей (решения Андрея 08.12.2026): если код уже есть у другого контрагента
или есть контрагент с похожим названием, ядро бросает PossibleDuplicateError со списком
совпадений. Интерфейс спрашивает «Всё равно сохранить?» и повторяет запрос с
allow_duplicate=True. Законный пример повтора кода: один человек как ФОП и как физлицо.
"""
import psycopg

from . import countries, numbering
from .errors import AccountingError
from .names import similar


class CounterpartyError(AccountingError):
    """Ошибка в данных контрагента."""


class PossibleDuplicateError(CounterpartyError):
    """Возможно, такой контрагент уже есть; нужно подтверждение пользователя.

    matches: [{"id", "name", "code", "reason": "code" | "name"}]
    """

    def __init__(self, matches: list[dict]):
        self.matches = matches
        lines = []
        for m in matches:
            why = f"тот же код {m['code']}" if m["reason"] == "code" else "похожее название"
            lines.append(f"«{m['name']}» ({m['country']}, код {m['code']}) — {why}")
        super().__init__("Возможно, этот контрагент уже есть:\n" + "\n".join(lines)
                         + "\nВсё равно сохранить?")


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


def validate_country(conn, country: str | None) -> str:
    """Страна регистрации; пусто — страна установки."""
    value = (country or "").strip().upper() or numbering.country(conn)
    if value not in countries.COUNTRIES:
        raise CounterpartyError(f"Страна «{value}» не найдена в списке стран")
    return value


def validate_code(conn, code: str | None, country: str | None = None) -> str:
    """Проверяет код контрагента по правилам его страны регистрации. Код обязателен."""
    country = validate_country(conn, country)
    value = (code or "").strip().replace(" ", "").upper()
    if country != "UA":
        if not value:
            raise CounterpartyError("Укажите налоговый номер контрагента в его стране")
        if not (2 <= len(value) <= 20 and value.isascii() and value.isalnum()):
            raise CounterpartyError("Налоговый номер: 2–20 латинских букв и цифр, без пробелов и знаков")
        return value
    if not value:
        raise CounterpartyError("Укажите код контрагента: ЄДРПОУ (8 цифр) или РНОКПП (10 цифр)")
    if not value.isdigit() or len(value) not in (8, 10):
        raise CounterpartyError("Код должен состоять из 8 цифр (ЄДРПОУ) или 10 цифр (РНОКПП)")
    if len(value) == 8 and edrpou_check_digit(value[:7]) != int(value[7]):
        raise CounterpartyError(f"Код ЄДРПОУ {value} не прошёл проверку контрольной цифры — проверьте опечатку")
    if len(value) == 10 and rnokpp_check_digit(value[:9]) != int(value[9]):
        raise CounterpartyError(f"Код РНОКПП {value} не прошёл проверку контрольной цифры — проверьте опечатку")
    return value


# --- Справочник -------------------------------------------------------------------------

def create_counterparty(conn: psycopg.Connection, name: str, code: str | None,
                        allow_duplicate: bool = False, country: str | None = None) -> int:
    name = _clean_name(name)
    country = validate_country(conn, country)
    code = validate_code(conn, code, country)
    with conn.transaction():
        _check_duplicates(conn, name, country, code, None, allow_duplicate)
        return conn.execute(
            "INSERT INTO catalog_counterparty (name, country, code) VALUES (%s, %s, %s) RETURNING id",
            (name, country, code),
        ).fetchone()["id"]


def update_counterparty(conn, counterparty_id: int, name: str, code: str | None,
                        allow_duplicate: bool = False, country: str | None = None) -> None:
    name = _clean_name(name)
    with conn.transaction():
        current = get_counterparty(conn, counterparty_id)
        country = validate_country(conn, country or current["country"])
        code = validate_code(conn, code, country)
        # Спрашиваем только о том, что изменилось: старые совпадения пользователь уже подтвердил.
        check_name = name if name.lower() != current["name"].strip().lower() else None
        code_changed = (country, code) != (current["country"], current["code"])
        _check_duplicates(conn, check_name, country, code if code_changed else None,
                          counterparty_id, allow_duplicate)
        conn.execute("UPDATE catalog_counterparty SET name = %s, country = %s, code = %s WHERE id = %s",
                     (name, country, code, counterparty_id))


def find_possible_duplicates(conn, name: str | None, country: str, code: str | None,
                             exclude_id: int | None = None) -> list[dict]:
    """Контрагенты с тем же кодом (в той же стране) или похожим названием."""
    matches, seen = [], set()
    if code:
        for r in conn.execute(
            "SELECT id, name, country, code FROM catalog_counterparty "
            "WHERE country = %s AND code = %s AND id IS DISTINCT FROM %s ORDER BY name",
            (country, code, exclude_id)).fetchall():
            matches.append({**r, "reason": "code"})
            seen.add(r["id"])
    if name:
        for r in conn.execute(
            "SELECT id, name, country, code FROM catalog_counterparty WHERE id IS DISTINCT FROM %s "
            "ORDER BY name", (exclude_id,)).fetchall():
            if r["id"] not in seen and similar(name, r["name"]):
                matches.append({**r, "reason": "name"})
    return matches


def list_counterparties(conn) -> list[dict]:
    return conn.execute("SELECT id, name, country, code, prices_include_vat, deletion_mark FROM catalog_counterparty ORDER BY name").fetchall()


def get_counterparty(conn, counterparty_id: int) -> dict:
    row = conn.execute("SELECT id, name, country, code, prices_include_vat, deletion_mark FROM catalog_counterparty WHERE id = %s",
                       (counterparty_id,)).fetchone()
    if row is None:
        raise CounterpartyError(f"Контрагент {counterparty_id} не найден")
    return row


def _clean_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise CounterpartyError("Наименование контрагента обязательно")
    return name


def _check_duplicates(conn, name: str | None, country: str, code: str | None, own_id: int | None,
                      allowed: bool) -> None:
    if allowed or (name is None and code is None):
        return
    # Двое одновременно вводят одного контрагента — второй увидит первого.
    conn.execute("SELECT pg_advisory_xact_lock(3, 0)")
    matches = find_possible_duplicates(conn, name, country, code, own_id)
    if matches:
        raise PossibleDuplicateError(matches)


def set_prices_include_vat(conn, counterparty_id: int, value: bool) -> None:
    """Как обычно указаны цены с этим контрагентом; подставляется в новые документы."""
    if conn.execute("UPDATE catalog_counterparty SET prices_include_vat = %s WHERE id = %s",
                    (bool(value), counterparty_id)).rowcount == 0:
        raise CounterpartyError(f"Контрагент {counterparty_id} не найден")
