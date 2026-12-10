"""Права пользователей: роли, таблица «раздел × действие», личные исключения (позиция 4, шаг 2).

Правила (Андрей 10.12.2026, docs/decisions.md):
- право — пара «раздел.действие», например «sale.post» (проводить реализации);
- у пользователя может быть несколько ролей; его права = права всех ролей
  плюс личные исключения («разрешить» / «запретить» отдельное право поверх ролей);
- готовые роли можно править; «Вернуть как было» восстанавливает исходный набор;
- особые права: видеть суммы и цены, видеть себестоимость и наценку
  (без сумм себестоимость не видна), изменение в закрытом периоде;
- всегда должен оставаться хотя бы один действующий пользователь с правом
  управлять пользователями — иначе программой некому управлять.
"""
from .errors import AccountingError

DOC_SECTIONS = {
    "purchase": "Поступление товаров", "sale": "Реализация товаров",
    "receipt": "Оприходование товаров", "issue": "Списание товаров",
    "revaluation": "Переоценка товаров",
}
CATALOG_SECTIONS = {
    "organizations": "Организации и учётная политика", "counterparties": "Контрагенты",
    "products": "Товары", "warehouses": "Склады", "prices": "Цены и виды цен",
    "currencies": "Валюты и курсы", "vat_rates": "Ставки НДС",
}
SECTIONS = {**DOC_SECTIONS, **CATALOG_SECTIONS,
            "stock": "Остатки и обороты", "history": "История изменений", "users": "Пользователи и права"}

ACTIONS = {"view": "Смотреть", "edit": "Создавать и изменять", "post": "Проводить",
           "mark": "Помечать на удаление", "delete": "Удалять помеченные"}

SPECIAL = {
    "special.see_sums": "Видеть суммы и цены",
    "special.see_cost": "Видеть себестоимость и наценку",
    "special.closed_period": "Изменение в закрытом периоде",
    # Выгрузка списков (в файл) — отдельное право: каждая выгрузка пишется в историю
    # (требование «Защиты программы»). Сама выгрузка появится вместе с первыми отчётами.
    "special.export": "Выгружать списки",
}


def _section_actions(section: str) -> list[str]:
    if section in DOC_SECTIONS:
        return ["view", "edit", "post", "mark", "delete"]
    if section in CATALOG_SECTIONS:
        return ["view", "edit", "mark", "delete"]
    if section == "users":
        return ["view", "edit"]
    return ["view"]


ALL_RIGHTS = [f"{s}.{a}" for s in SECTIONS for a in _section_actions(s)] + list(SPECIAL)

# Документы с ценами: изменять их без права видеть суммы нельзя (цены не видны).
PRICED_DOCS = {"purchase", "sale", "receipt", "revaluation"}


def right_name(right: str) -> str:
    if right in SPECIAL:
        return SPECIAL[right]
    section, action = right.split(".")
    return f"{ACTIONS[action]} — {SECTIONS[section]}"


def _all(sections, actions=None) -> set[str]:
    return {f"{s}.{a}" for s in sections for a in _section_actions(s) if actions is None or a in actions}


_VIEW_ALL = _all(SECTIONS, {"view"}) - {"users.view"}
_REF_VIEW = _all(["organizations", "products", "warehouses", "currencies", "vat_rates", "stock"], {"view"})
_DOC_WORK = {"view", "edit", "post", "mark"}

# Готовые роли: код -> (название, описание, права). Права — исходный набор для «Вернуть как было».
BUILTIN_ROLES = {
    "admin": ("Администратор", "Пользователи и права. Учёт только смотрит: документы не создаёт и не проводит",
              _VIEW_ALL | {"users.view", "users.edit", "special.see_sums"}),
    "chief_accountant": ("Главный бухгалтер", "Весь учёт, учётная политика, удаление помеченных, закрытый период",
                         set(ALL_RIGHTS) - {"users.view", "users.edit"}),
    "accountant": ("Бухгалтер", "Все документы и справочники; без учётной политики, удаления и закрытого периода",
                   _all(DOC_SECTIONS, _DOC_WORK) | _all(CATALOG_SECTIONS, {"view", "edit", "mark"})
                   - {"organizations.edit", "organizations.mark"}
                   | {"stock.view", "special.see_sums", "special.see_cost"}),
    "purchasing": ("Менеджер по закупкам", "Поступления, поставщики, товары, закупочные цены",
                   _REF_VIEW | _all(["purchase"], _DOC_WORK) | _all(["counterparties"], {"view", "edit", "mark"})
                   | {"products.edit", "prices.view", "special.see_sums", "special.see_cost"}),
    "sales": ("Менеджер по продажам", "Реализации, покупатели, остатки и цены продажи; без себестоимости и наценки",
              _REF_VIEW | _all(["sale"], _DOC_WORK) | _all(["counterparties"], {"view", "edit", "mark"})
              | {"prices.view", "special.see_sums"}),
    "storekeeper": ("Кладовщик", "Списание, остатки, просмотр приходов и расходов; только количество, без сумм",
                    _REF_VIEW | _all(["issue"], _DOC_WORK)
                    | {"purchase.view", "sale.view", "receipt.view", "counterparties.view"}),
    "director": ("Руководитель", "Смотрит всё, включая себестоимость и прибыль; ничего не меняет",
                 _VIEW_ALL | {"special.see_sums", "special.see_cost", "special.export"}),
    "auditor": ("Аудитор", "Только просмотр. Доступ выдаётся на срок",
                _VIEW_ALL | {"special.see_sums", "special.see_cost", "special.export"}),
}


class RightsError(AccountingError):
    """Нет права на действие."""


class RoleError(AccountingError):
    """Ошибка в настройке ролей."""


def setup_builtin_roles(conn) -> None:
    for code, (name, description, rights) in BUILTIN_ROLES.items():
        role_id = conn.execute(
            "INSERT INTO role (code, name, description) VALUES (%s, %s, %s) RETURNING id",
            (code, name, description)).fetchone()["id"]
        _write_rights(conn, role_id, rights)


def _write_rights(conn, role_id: int, rights) -> None:
    unknown = set(rights) - set(ALL_RIGHTS)
    if unknown:
        raise RoleError(f"Неизвестные права: {', '.join(sorted(unknown))}")
    conn.execute("DELETE FROM role_right WHERE role_id = %s", (role_id,))
    for r in sorted(rights):
        conn.execute("INSERT INTO role_right (role_id, right_code) VALUES (%s, %s)", (role_id, r))


def role_id(conn, code: str) -> int:
    return conn.execute("SELECT id FROM role WHERE code = %s", (code,)).fetchone()["id"]


# ---------- Роли ----------

def list_roles(conn) -> list[dict]:
    roles = conn.execute("SELECT id, code, name, description FROM role ORDER BY id").fetchall()
    rights = {}
    for r in conn.execute("SELECT role_id, right_code FROM role_right").fetchall():
        rights.setdefault(r["role_id"], []).append(r["right_code"])
    users = {}
    for r in conn.execute("SELECT role_id, count(*) AS n FROM user_role GROUP BY role_id").fetchall():
        users[r["role_id"]] = r["n"]
    for role in roles:
        role["rights"] = sorted(rights.get(role["id"], []))
        role["users"] = users.get(role["id"], 0)
        role["builtin"] = role["code"] is not None
        role["changed"] = role["builtin"] and set(role["rights"]) != BUILTIN_ROLES[role["code"]][2]
    return roles


def create_role(conn, name: str, rights, description: str = "") -> int:
    name = (name or "").strip()
    if not name:
        raise RoleError("Укажите название роли")
    with conn.transaction():
        if conn.execute("SELECT 1 FROM role WHERE lower(name) = lower(%s)", (name,)).fetchone():
            raise RoleError(f"Роль «{name}» уже есть")
        rid = conn.execute("INSERT INTO role (name, description) VALUES (%s, %s) RETURNING id",
                           (name, description or "")).fetchone()["id"]
        _write_rights(conn, rid, rights)
    return rid


def update_role(conn, rid: int, *, name: str | None = None, rights=None, description: str | None = None) -> None:
    with conn.transaction():
        had_manager = lock_access_changes(conn)
        role = conn.execute("SELECT * FROM role WHERE id = %s FOR UPDATE", (rid,)).fetchone()
        if role is None:
            raise RoleError(f"Роль {rid} не найдена")
        if name is not None:
            if not name.strip():
                raise RoleError("Укажите название роли")
            if conn.execute("SELECT 1 FROM role WHERE lower(name) = lower(%s) AND id <> %s",
                            (name.strip(), rid)).fetchone():
                raise RoleError(f"Роль «{name.strip()}» уже есть")
            conn.execute("UPDATE role SET name = %s WHERE id = %s", (name.strip(), rid))
        if description is not None:
            conn.execute("UPDATE role SET description = %s WHERE id = %s", (description, rid))
        if rights is not None:
            _write_rights(conn, rid, rights)
            check_manager_left(conn, had_manager)


def reset_role(conn, rid: int) -> None:
    """«Вернуть как было»: исходный набор прав готовой роли."""
    role = conn.execute("SELECT code FROM role WHERE id = %s", (rid,)).fetchone()
    if role is None or role["code"] is None:
        raise RoleError("Вернуть исходные права можно только у готовой роли")
    update_role(conn, rid, rights=BUILTIN_ROLES[role["code"]][2], name=BUILTIN_ROLES[role["code"]][0])


def delete_role(conn, rid: int) -> None:
    with conn.transaction():
        role = conn.execute("SELECT code, name FROM role WHERE id = %s FOR UPDATE", (rid,)).fetchone()
        if role is None:
            raise RoleError(f"Роль {rid} не найдена")
        if role["code"] is not None:
            raise RoleError("Готовую роль удалить нельзя: её можно изменить или не назначать")
        n = conn.execute("SELECT count(*) AS n FROM user_role WHERE role_id = %s", (rid,)).fetchone()["n"]
        if n:
            raise RoleError(f"Роль «{role['name']}» назначена пользователям ({n}): сначала снимите её")
        conn.execute("DELETE FROM role WHERE id = %s", (rid,))


# ---------- Права пользователя ----------

def user_roles(conn, user_id: int) -> list[int]:
    return [r["role_id"] for r in conn.execute(
        "SELECT role_id FROM user_role WHERE user_id = %s ORDER BY role_id", (user_id,)).fetchall()]


def user_overrides(conn, user_id: int) -> dict[str, bool]:
    return {r["right_code"]: r["allowed"] for r in conn.execute(
        "SELECT right_code, allowed FROM user_right WHERE user_id = %s", (user_id,)).fetchall()}


def set_user_access(conn, user_id: int, *, roles: list[int] | None = None,
                    overrides: dict[str, bool] | None = None) -> None:
    """Роли и личные исключения пользователя (то, что передано, заменяется целиком)."""
    with conn.transaction():
        had_manager = lock_access_changes(conn)
        if roles is not None:
            known = {r["id"] for r in conn.execute("SELECT id FROM role WHERE id = ANY(%s)", (roles,)).fetchall()}
            if set(roles) - known:
                raise RoleError("Указана несуществующая роль")
            conn.execute("DELETE FROM user_role WHERE user_id = %s", (user_id,))
            for rid in sorted(set(roles)):
                conn.execute("INSERT INTO user_role (user_id, role_id) VALUES (%s, %s)", (user_id, rid))
        if overrides is not None:
            unknown = set(overrides) - set(ALL_RIGHTS)
            if unknown:
                raise RoleError(f"Неизвестные права: {', '.join(sorted(unknown))}")
            conn.execute("DELETE FROM user_right WHERE user_id = %s", (user_id,))
            for code, allowed in sorted(overrides.items()):
                conn.execute("INSERT INTO user_right (user_id, right_code, allowed) VALUES (%s, %s, %s)",
                             (user_id, code, bool(allowed)))
        check_manager_left(conn, had_manager)


def effective_rights(conn, user_id: int) -> set[str]:
    """Права пользователя: роли + личные «разрешить» − личные «запретить»."""
    rows = conn.execute(
        "SELECT rr.right_code FROM user_role ur JOIN role_right rr ON rr.role_id = ur.role_id "
        "WHERE ur.user_id = %s", (user_id,)).fetchall()
    rights = {r["right_code"] for r in rows}
    for code, allowed in user_overrides(conn, user_id).items():
        (rights.add if allowed else rights.discard)(code)
    # Без права смотреть суммы себестоимость тоже не видна; без просмотра раздела — ничего в нём.
    if "special.see_sums" not in rights:
        rights.discard("special.see_cost")
    for section in SECTIONS:
        if f"{section}.view" not in rights:
            rights -= {f"{section}.{a}" for a in ACTIONS}
    return rights


def require(rights: set[str], right: str) -> None:
    if right not in rights:
        raise RightsError(f"Нет права «{right_name(right)}». Обратитесь к администратору")


def require_doc_edit(rights: set[str], doc_type: str) -> None:
    require(rights, f"{doc_type}.edit")
    if doc_type in PRICED_DOCS and "special.see_sums" not in rights:
        raise RightsError(f"Нет права «{SPECIAL['special.see_sums']}»: в документе «{DOC_SECTIONS[doc_type]}» "
                          "есть цены, изменять его без этого права нельзя. Обратитесь к администратору")


def can_manage_users(conn, user_id: int) -> bool:
    return "users.edit" in effective_rights(conn, user_id)


def lock_access_changes(conn) -> bool:
    """Изменения прав, ролей и блокировки выполняются по одному, чтобы проверка «остался ли
    кто-то, кто управляет пользователями» не обошлась параллельной правкой.
    Возвращает, есть ли такой пользователь сейчас (до изменения)."""
    conn.execute("SELECT pg_advisory_xact_lock(3, 0)")
    return _manager_exists(conn)


def _manager_exists(conn) -> bool:
    return any(can_manage_users(conn, u["id"])
               for u in conn.execute("SELECT id FROM app_user WHERE NOT blocked").fetchall())


def check_manager_left(conn, had_manager: bool) -> None:
    """Если до изменения управлять пользователями было кому, после — тоже должно быть."""
    if had_manager and not _manager_exists(conn):
        raise RoleError("После этого изменения не останется ни одного действующего пользователя с правом "
                        "управлять пользователями — программой будет некому управлять. Изменение не сохранено")


# ---------- Скрытие сумм и себестоимости ----------

_DOC_SUMS = ("amount", "vat_amount")
_LINE_SUMS = ("price", "old_price", "amount", "vat_amount", "net_amount", "net_base", "vat_base",
              "retail_value", "retail_vat")
_LINE_COST = ("cost", "retail_margin", "loss")


def hide_document(doc: dict, rights: set[str]) -> dict:
    sums, cost = "special.see_sums" in rights, "special.see_cost" in rights
    if not sums:
        for f in _DOC_SUMS:
            doc[f] = None
    for ln in doc.get("lines", []):
        for f in (() if sums else _LINE_SUMS) + (() if cost else _LINE_COST):
            if f in ln:
                ln[f] = None
    return doc


def hide_stock(rows: list[dict], rights: set[str], fields: tuple[str, ...]) -> list[dict]:
    """Стоимость остатков и оборотов — это себестоимость: без права видеть её — пусто."""
    if "special.see_cost" not in rights:
        for r in rows:
            for f in fields:
                r[f] = None
    return rows


# Вид объекта пометки на удаление -> раздел прав.
MARK_SECTIONS = {"organization": "organizations", "counterparty": "counterparties", "warehouse": "warehouses",
                 "product": "products", "currency": "currencies", "vat_rate": "vat_rates", "price_kind": "prices"}


def object_section(obj: dict) -> str:
    """Раздел прав объекта из списка помеченных (у документа — его вид)."""
    return obj["doc_type"] if obj["kind"] == "document" else MARK_SECTIONS[obj["kind"]]


# ---------- Доступ по организациям и складам ----------
# Пустой список — доступны все (по умолчанию, Андрей 10.12.2026). Новая организация или склад
# у пользователя с ограничением сами не появляются: их добавляет администратор.

def user_scope(conn, user_id: int) -> dict:
    orgs = {r["organization_id"] for r in conn.execute(
        "SELECT organization_id FROM user_organization WHERE user_id = %s", (user_id,)).fetchall()}
    whs = {r["warehouse_id"] for r in conn.execute(
        "SELECT warehouse_id FROM user_warehouse WHERE user_id = %s", (user_id,)).fetchall()}
    return {"organizations": orgs or None, "warehouses": whs or None}


def set_user_scope(conn, user_id: int, *, organizations: list[int] | None = None,
                   warehouses: list[int] | None = None) -> None:
    """Заменяет списки доступных организаций и складов (пустой список — все)."""
    with conn.transaction():
        if organizations is not None:
            conn.execute("DELETE FROM user_organization WHERE user_id = %s", (user_id,))
            for oid in sorted(set(organizations)):
                conn.execute("INSERT INTO user_organization (user_id, organization_id) VALUES (%s, %s)", (user_id, oid))
        if warehouses is not None:
            conn.execute("DELETE FROM user_warehouse WHERE user_id = %s", (user_id,))
            for wid in sorted(set(warehouses)):
                conn.execute("INSERT INTO user_warehouse (user_id, warehouse_id) VALUES (%s, %s)", (user_id, wid))


def in_scope(scope: dict, organization_id: int | None = None, warehouse_id: int | None = None) -> bool:
    orgs, whs = scope["organizations"], scope["warehouses"]
    return ((orgs is None or organization_id is None or organization_id in orgs)
            and (whs is None or warehouse_id is None or warehouse_id in whs))


def require_scope(conn, scope: dict, organization_id: int | None = None, warehouse_id: int | None = None) -> None:
    orgs, whs = scope["organizations"], scope["warehouses"]
    if orgs is not None and organization_id is not None and organization_id not in orgs:
        name = conn.execute("SELECT name FROM catalog_organization WHERE id = %s", (organization_id,)).fetchone()
        raise RightsError(f"Нет доступа к организации «{name['name'] if name else organization_id}». "
                          "Обратитесь к администратору")
    if whs is not None and warehouse_id is not None and warehouse_id not in whs:
        name = conn.execute("SELECT name FROM catalog_warehouse WHERE id = %s", (warehouse_id,)).fetchone()
        raise RightsError(f"Нет доступа к складу «{name['name'] if name else warehouse_id}». "
                          "Обратитесь к администратору")


def unrestricted(scope: dict) -> bool:
    return scope["organizations"] is None and scope["warehouses"] is None


def intersect_scope(a: dict, b: dict) -> dict:
    """Доступ, который есть и у a, и у b (None — все)."""
    def both(x, y):
        if x is None:
            return y
        return x if y is None else x & y
    return {k: both(a[k], b[k]) for k in ("organizations", "warehouses")}


def view_as(conn, viewer_id: int, target_id: int) -> tuple[set[str], dict]:
    """Права и доступ для просмотра «глазами пользователя».

    Видимость данных (просмотр разделов, суммы, себестоимость, выгрузка, организации и склады) —
    только та, что есть у обоих: смотрящий не увидит больше, чем видит сам (иначе это обход прав).
    Действия (создать, провести, пометить, удалить, закрытый период) — как у пользователя, чтобы
    было видно, какие кнопки ему доступны; выполнить их в этом режиме нельзя (только просмотр)."""
    mine, theirs = effective_rights(conn, viewer_id), effective_rights(conn, target_id)
    data = {f"{s}.view" for s in SECTIONS} | {"special.see_sums", "special.see_cost", "special.export"}
    rights = {r for r in theirs if r not in data or r in mine}
    rights = {r for r in rights if r.split(".")[0] == "special" or f"{r.split('.')[0]}.view" in rights}
    if "special.see_sums" not in rights:
        rights.discard("special.see_cost")
    return rights, intersect_scope(user_scope(conn, viewer_id), user_scope(conn, target_id))


def matrix(conn) -> list[dict]:
    """«Кто что может»: действующие пользователи с итоговыми правами и доступом."""
    rows = conn.execute("SELECT id, login, full_name, valid_until FROM app_user WHERE NOT blocked "
                        "AND (valid_until IS NULL OR valid_until >= current_date) "
                        "ORDER BY lower(full_name), id").fetchall()
    result = []
    for r in rows:
        scope = user_scope(conn, r["id"])
        result.append({**r, "rights": sorted(effective_rights(conn, r["id"])),
                       "organizations": sorted(scope["organizations"] or []),
                       "warehouses": sorted(scope["warehouses"] or [])})
    return result
