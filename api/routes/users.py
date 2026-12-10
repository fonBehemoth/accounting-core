"""Пользователи, роли и права."""
from fastapi import APIRouter, Depends, Request

from core import audit, rights, users

from ..deps import actor, current_user, get_conn, log_change, need
from .approvals import submit
from ..schemas import DomainSettings, MatrixUser, PasswordReset, Right, Role, RoleIn, RoleUpdate, User, UserAccess, UserIn, UserUpdate

router = APIRouter(tags=["Пользователи и права"])


@router.get("/users", response_model=list[User], dependencies=[need("users.view")])
def list_users(conn=Depends(get_conn)):
    return users.list_users(conn)


@router.post("/users", response_model=User, status_code=201, dependencies=[need("users.edit")])
def create_user(body: UserIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    """Пользователь создаётся сразу без прав; роли — как изменение прав (у не владельца ждут подтверждения)."""
    with conn.transaction():
        if not body.domain and not body.password:
            raise users.UserError("Укажите пароль или отметьте «Входит паролем Windows»")
        uid = users.create_user(conn, body.login, body.full_name, body.password, domain=body.domain)
        log_change(conn, request, user, "user", uid, None, _snap(conn, uid), event="user_created",
                   name=body.full_name)
        result = users.get_user(conn, uid)
        if body.roles:
            pending = submit(conn, request, user, "access", uid, {"roles": body.roles},
                             f"роли нового пользователя {body.full_name}: {_role_names(conn, body.roles)}")
            result = users.get_user(conn, uid)
            if pending is not None:
                result["notice"] = ("Пользователь создан без прав. Роли вступят в силу после подтверждения владельцем.")
    return result


@router.put("/users/{user_id}", response_model=User, dependencies=[need("users.edit")])
def update_user(user_id: int, body: UserUpdate, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        before = _snap(conn, user_id)
        extra = {"valid_until": body.valid_until} if "valid_until" in body.model_fields_set else {}
        users.update_user(conn, user_id, full_name=body.full_name, blocked=body.blocked, **extra)
        after = _snap(conn, user_id)
        event = ("user_blocked" if after["blocked"] else "user_unblocked") \
            if before["blocked"] != after["blocked"] else "user_changed"
        log_change(conn, request, user, "user", user_id, before, after, event=event, name=after["full_name"])
    return users.get_user(conn, user_id)


@router.put("/users/{user_id}/access", response_model=User, dependencies=[need("users.edit")])
def set_access(user_id: int, body: UserAccess, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    """Роли, личные исключения, доступные организации и склады (переданное заменяется целиком;
    пустой список организаций или складов — все). Не владелец — ждёт подтверждения (202)."""
    target = users.get_user(conn, user_id)
    payload = body.model_dump(exclude_none=True)
    pending = submit(conn, request, user, "access", user_id, payload, f"права пользователя {target['full_name']}")
    return pending or users.get_user(conn, user_id)


@router.post("/users/{user_id}/password", response_model=User, dependencies=[need("users.edit")])
def reset_password(user_id: int, body: PasswordReset, request: Request, conn=Depends(get_conn),
                   user=Depends(current_user)):
    """Новый пароль от администратора; при входе пользователь обязан его сменить.
    Сброс чужого пароля даёт возможность войти под этим человеком — поэтому у не владельца
    ждёт подтверждения (202). Пароль в ожидании хранится только как хеш."""
    target = users.get_user(conn, user_id)
    password_hash = users.check_new_password(conn, user_id, body.password)
    pending = submit(conn, request, user, "password_reset", user_id, {"password_hash": password_hash},
                     f"сброс пароля пользователя {target['full_name']}")
    return pending or users.get_user(conn, user_id)


@router.post("/users/{user_id}/domain-login", response_model=User, dependencies=[need("users.edit")])
def set_domain_login(user_id: int, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    """Перевести на вход паролем Windows (пароль программы удаляется). У не владельца — ждёт подтверждения."""
    from core import domain
    if domain.get_settings(conn) is None:
        raise users.UserError("Сначала настройте вход через домен")
    target = users.get_user(conn, user_id)
    pending = submit(conn, request, user, "domain_login", user_id, {},
                     f"вход паролем Windows для пользователя {target['full_name']}")
    return pending or users.get_user(conn, user_id)


@router.get("/domain-settings", response_model=DomainSettings | None, dependencies=[need("users.view")])
def get_domain_settings(conn=Depends(get_conn)):
    from core import domain
    return domain.get_settings(conn)


@router.put("/domain-settings", response_model=DomainSettings | None, dependencies=[need("users.edit")])
def put_domain_settings(body: DomainSettings | None, request: Request, conn=Depends(get_conn),
                        user=Depends(current_user)):
    """Адрес контроллера домена. Пусто — вход через домен выключен. У не владельца — ждёт подтверждения."""
    from core import domain
    settings = domain.validate(body.url, body.upn_suffix, body.starttls) if body else None
    summary = f"вход через домен: {settings['url']} ({settings['upn_suffix']})" if settings else "выключить вход через домен"
    pending = submit(conn, request, user, "domain_settings", 0, {"settings": settings}, summary)
    return pending or domain.get_settings(conn)


@router.get("/rights/matrix", response_model=list[MatrixUser], dependencies=[need("users.view")])
def rights_matrix(conn=Depends(get_conn)):
    """«Кто что может»: действующие пользователи и их итоговые права."""
    return rights.matrix(conn)


@router.get("/rights", response_model=list[Right], dependencies=[need("users.view")])
def list_rights():
    """Все права программы: раздел, действие, название — для таблицы прав."""
    result = []
    for code in rights.ALL_RIGHTS:
        section, action = code.split(".")
        result.append({"code": code, "name": rights.right_name(code),
                       "section": rights.SECTIONS.get(section, "Особые права"),
                       "action": rights.ACTIONS.get(action, rights.SPECIAL.get(code))})
    return result


@router.get("/roles", response_model=list[Role], dependencies=[need("users.view")])
def list_roles(conn=Depends(get_conn)):
    return rights.list_roles(conn)


def _role(conn, rid):
    role = next((r for r in rights.list_roles(conn) if r["id"] == rid), None)
    if role is None:
        raise rights.RoleError(f"Роль {rid} не найдена")
    return {k: v for k, v in role.items() if k not in ("users", "changed")}  # без служебных счётчиков


def _role_names(conn, ids) -> str:
    names = {r["id"]: r["name"] for r in rights.list_roles(conn)}
    return ", ".join(names.get(i, str(i)) for i in ids)


def _snap(conn, user_id: int) -> dict:
    """Пользователь для истории: без служебных полей входа."""
    u = users.get_user(conn, user_id)
    return {k: u[k] for k in ("login", "full_name", "blocked", "valid_until", "roles", "overrides", "organizations",
                              "warehouses")}


@router.post("/roles", response_model=Role, status_code=201, dependencies=[need("users.edit")])
def create_role(body: RoleIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        rid = rights.create_role(conn, body.name, body.rights, body.description)
        log_change(conn, request, user, "role", rid, None, _role(conn, rid), event="role_created")
    return _role(conn, rid)


@router.put("/roles/{role_id}", response_model=Role, dependencies=[need("users.edit")])
def update_role(role_id: int, body: RoleUpdate, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    """Права роли меняют права всех, у кого она есть; у не владельца ждут подтверждения (202)."""
    role = _role(conn, role_id)
    pending = submit(conn, request, user, "role", role_id, body.model_dump(exclude_none=True),
                     f"права роли «{role['name']}»")
    return pending or next(r for r in rights.list_roles(conn) if r["id"] == role_id)


@router.post("/roles/{role_id}/reset", response_model=Role, dependencies=[need("users.edit")])
def reset_role(role_id: int, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    """«Вернуть как было» для готовой роли."""
    role = _role(conn, role_id)
    if not role["builtin"]:
        raise rights.RoleError("Вернуть исходные права можно только у готовой роли")
    pending = submit(conn, request, user, "role", role_id, {"reset": True}, f"вернуть исходные права роли «{role['name']}»")
    return pending or next(r for r in rights.list_roles(conn) if r["id"] == role_id)


@router.delete("/roles/{role_id}", status_code=204, dependencies=[need("users.edit")])
def delete_role(role_id: int, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        before = _role(conn, role_id)
        rights.delete_role(conn, role_id)
        log_change(conn, request, user, "role", role_id, before, None, event="role_deleted")
