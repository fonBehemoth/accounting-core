"""Справочник «Организации» и префиксы организаций.

Префикс организации (2–3 буквы) стоит в начале номеров её документов: КЛ-ПР-000015.
- при создании программа предлагает префикс по названию, пользователь может его исправить;
- префикс проверяется (алфавит страны, длина, только буквы) и должен быть уникальным;
- после первого документа организации префикс изменить нельзя.
"""
import psycopg

from . import numbering
from .names import words as _name_words
from .errors import AccountingError


class OrganizationError(AccountingError):
    """Ошибка в данных организации."""


# Латиница -> украинская кириллица (для подбора префикса по латинскому названию).
_LAT_TO_UA = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "АБКДЕФГХІЙКЛМНОПКРСТУВВКИЗ"))
# Буквы других кириллических алфавитов -> ближайшие украинские.
_CYR_TO_UA = {"Ы": "И", "Э": "Е", "Ё": "Е", "Ъ": "", "Ь": ""}


def _to_alphabet(text: str, alphabet: str) -> str:
    out = []
    for ch in text.upper():
        if ch in alphabet:
            out.append(ch)
        elif alphabet[0] == "А":  # кириллический алфавит страны
            out.append(_LAT_TO_UA.get(ch, _CYR_TO_UA.get(ch, "")))
    return "".join(c for c in out if c in alphabet)


def _candidates(name: str, alphabet: str):
    words = [_to_alphabet(w, alphabet) for w in _name_words(name)]
    words = [w for w in words if w]
    if not words:
        return
    initials = "".join(w[0] for w in words)
    if len(initials) >= 2:
        yield initials[:2]
    if len(initials) >= 3:
        yield initials[:3]
    first = words[0]
    if len(words) >= 2:
        for i in range(1, len(words[1])):   # инициалы + буква второго слова: КЛО, КЛГ...
            yield words[0][0] + words[1][0] + words[1][i]
    for i in range(1, len(first)):          # первая буква + буква первого слова: КЕ, КЛ...
        yield first[0] + first[i]
    for ch in alphabet:                     # крайний случай: первая буква + любая
        yield first[0] + ch
    for a in alphabet:
        for b in alphabet:
            yield first[0] + a + b


def suggest_prefix(conn, name: str, exclude_id: int | None = None) -> str:
    """Предлагает свободный префикс по названию организации."""
    alphabet = numbering.alphabet(conn)
    taken = {r["prefix"] for r in conn.execute(
        "SELECT prefix FROM catalog_organization WHERE id IS DISTINCT FROM %s", (exclude_id,)).fetchall()}
    for cand in _candidates(name or "", alphabet):
        if 2 <= len(cand) <= 3 and cand not in taken:
            return cand
    raise OrganizationError("Не удалось подобрать префикс по названию — введите его вручную")


def create_organization(conn: psycopg.Connection, name: str, prefix: str | None = None) -> int:
    name = _clean_name(name)
    with conn.transaction():
        conn.execute("LOCK TABLE catalog_organization IN SHARE ROW EXCLUSIVE MODE")
        prefix = numbering.validate_prefix(conn, prefix) if (prefix or "").strip() \
            else suggest_prefix(conn, name)
        _check_unique(conn, prefix, None)
        return conn.execute(
            "INSERT INTO catalog_organization (name, prefix) VALUES (%s, %s) RETURNING id",
            (name, prefix),
        ).fetchone()["id"]


def update_organization(conn, organization_id: int, name: str, prefix: str) -> None:
    name = _clean_name(name)
    with conn.transaction():
        conn.execute("LOCK TABLE catalog_organization IN SHARE ROW EXCLUSIVE MODE")
        # Ждём документы этой организации, которые создаются прямо сейчас, затем проверяем.
        conn.execute("SELECT 1 FROM catalog_organization WHERE id = %s FOR UPDATE", (organization_id,))
        org = get_organization(conn, organization_id)
        prefix = numbering.validate_prefix(conn, prefix)
        if prefix != org["prefix"]:
            if org["has_documents"]:
                raise OrganizationError(
                    f"Префикс «{org['prefix']}» уже используется в номерах документов и не может быть изменён")
            _check_unique(conn, prefix, organization_id)
        conn.execute("UPDATE catalog_organization SET name = %s, prefix = %s WHERE id = %s",
                     (name, prefix, organization_id))


def get_organization(conn, organization_id: int) -> dict:
    row = conn.execute(_SELECT + " WHERE o.id = %s", (organization_id,)).fetchone()
    if row is None:
        raise OrganizationError(f"Организация {organization_id} не найдена")
    return row


def list_organizations(conn) -> list[dict]:
    return conn.execute(_SELECT + " ORDER BY o.name").fetchall()


_SELECT = ("SELECT o.id, o.name, o.prefix, o.vat_payer, o.cost_method, o.margin_includes_vat, o.deletion_mark, "
           "EXISTS (SELECT 1 FROM document d WHERE d.organization_id = o.id) AS has_documents "
           "FROM catalog_organization o")


def _clean_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise OrganizationError("Наименование организации обязательно")
    return name


def _check_unique(conn, prefix: str, own_id: int | None) -> None:
    row = conn.execute(
        "SELECT name FROM catalog_organization WHERE prefix = %s AND id IS DISTINCT FROM %s",
        (prefix, own_id),
    ).fetchone()
    if row:
        raise OrganizationError(f"Префикс «{prefix}» уже занят организацией «{row['name']}»")


def set_vat_payer(conn, organization_id: int, vat_payer: bool) -> None:
    """Плательщик НДС или нет. Не плательщик продаёт «Без НДС».
    Действует на документы, которые записываются после изменения."""
    if conn.execute("UPDATE catalog_organization SET vat_payer = %s WHERE id = %s",
                    (bool(vat_payer), organization_id)).rowcount == 0:
        raise OrganizationError(f"Организация {organization_id} не найдена")


COST_METHODS = {"average": "Средневзвешенная", "fifo": "ФИФО", "retail": "По цене продажи"}


def set_cost_method(conn, organization_id: int, method: str) -> None:
    """Метод оценки выбытия запасов (учётная политика организации).

    Пока у организации есть проведённые движения, метод не меняется: иначе себестоимость
    уже закрытых периодов тихо изменилась бы. Смена метода с даты — позже.
    """
    if method not in COST_METHODS:
        raise OrganizationError(f"Неизвестный метод себестоимости: {method}")
    with conn.transaction():
        org = get_organization(conn, organization_id)
        if org["cost_method"] == method:
            return
        _check_no_movements(conn, org, "метод себестоимости")
        conn.execute("UPDATE catalog_organization SET cost_method = %s WHERE id = %s", (method, organization_id))


def set_margin_includes_vat(conn, organization_id: int, value: bool) -> None:
    """Метод «по цене продажи»: входит ли НДС в торговую наценку (учётная политика организации).

    Как и метод, меняется только пока у организации нет проведённых документов.
    """
    with conn.transaction():
        org = get_organization(conn, organization_id)
        if org["margin_includes_vat"] == bool(value):
            return
        _check_no_movements(conn, org, "настройку «НДС в наценке»")
        conn.execute("UPDATE catalog_organization SET margin_includes_vat = %s WHERE id = %s",
                     (bool(value), organization_id))


def _check_no_movements(conn, org: dict, what: str) -> None:
    conn.execute("SELECT id FROM catalog_organization WHERE id = %s FOR UPDATE", (org["id"],))
    if conn.execute("SELECT 1 FROM reg_stock_movement WHERE organization_id = %s LIMIT 1",
                    (org["id"],)).fetchone():
        raise OrganizationError(
            f"У организации «{org['name']}» уже есть проведённые документы — {what} изменить нельзя")
