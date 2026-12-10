"""Пользователи, роли и права."""
from fastapi import APIRouter, Depends, Request

from core import audit, rights, users

from ..deps import actor, current_user, get_conn, log_change, need
from ..schemas import PasswordReset, Right, Role, RoleIn, RoleUpdate, User, UserAccess, UserIn, UserUpdate

router = APIRouter(tags=["Пользователи и права"])


@router.get("/users", response_model=list[User], dependencies=[need("users.view")])
def list_users(conn=Depends(get_conn)):
    return users.list_users(conn)


@router.post("/users", response_model=User, status_code=201, dependencies=[need("users.edit")])
def create_user(body: UserIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        uid = users.create_user(conn, body.login, body.full_name, body.password, roles=body.roles)
        log_change(conn, request, user, "user", uid, None, _snap(conn, uid), event="user_created",
                   name=body.full_name)
    return users.get_user(conn, uid)


@router.put("/users/{user_id}", response_model=User, dependencies=[need("users.edit")])
def update_user(user_id: int, body: UserUpdate, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        before = _snap(conn, user_id)
        users.update_user(conn, user_id, full_name=body.full_name, blocked=body.blocked)
        after = _snap(conn, user_id)
        event = ("user_blocked" if after["blocked"] else "user_unblocked") \
            if before["blocked"] != after["blocked"] else "user_changed"
        log_change(conn, request, user, "user", user_id, before, after, event=event, name=after["full_name"])
    return users.get_user(conn, user_id)


@router.put("/users/{user_id}/access", response_model=User, dependencies=[need("users.edit")])
def set_access(user_id: int, body: UserAccess, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    """Роли, личные исключения, доступные организации и склады (переданное заменяется целиком;
    пустой список организаций или складов — все)."""
    with conn.transaction():
        before = _snap(conn, user_id)
        rights.set_user_access(conn, user_id, roles=body.roles, overrides=body.overrides)
        rights.set_user_scope(conn, user_id, organizations=body.organizations, warehouses=body.warehouses)
        after = _snap(conn, user_id)
        log_change(conn, request, user, "user", user_id, before, after, event="access_changed", name=after["full_name"])
    return users.get_user(conn, user_id)


@router.post("/users/{user_id}/password", response_model=User, dependencies=[need("users.edit")])
def reset_password(user_id: int, body: PasswordReset, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    """Новый пароль от администратора; при входе пользователь обязан его сменить."""
    with conn.transaction():
        users.reset_password(conn, user_id, body.password)
        audit.record(conn, actor(request, user), "password_reset", object_kind="user", object_id=user_id,
                     object_name=users.get_user(conn, user_id)["full_name"])
    return users.get_user(conn, user_id)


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
    return {k: v for k, v in role.items() if k not in ("users", "changed")}


def _snap(conn, user_id: int) -> dict:
    """Пользователь для истории: без служебных полей входа."""
    u = users.get_user(conn, user_id)
    return {k: u[k] for k in ("login", "full_name", "blocked", "roles", "overrides", "organizations", "warehouses")}


@router.post("/roles", response_model=Role, status_code=201, dependencies=[need("users.edit")])
def create_role(body: RoleIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        rid = rights.create_role(conn, body.name, body.rights, body.description)
        log_change(conn, request, user, "role", rid, None, _role(conn, rid), event="role_created")
    return _role(conn, rid)


@router.put("/roles/{role_id}", response_model=Role, dependencies=[need("users.edit")])
def update_role(role_id: int, body: RoleUpdate, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        before = _role(conn, role_id)
        rights.update_role(conn, role_id, name=body.name, rights=body.rights, description=body.description)
        log_change(conn, request, user, "role", role_id, before, _role(conn, role_id), event="role_changed")
    return _role(conn, role_id)


@router.post("/roles/{role_id}/reset", response_model=Role, dependencies=[need("users.edit")])
def reset_role(role_id: int, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    """«Вернуть как было» для готовой роли."""
    with conn.transaction():
        before = _role(conn, role_id)
        rights.reset_role(conn, role_id)
        log_change(conn, request, user, "role", role_id, before, _role(conn, role_id), event="role_changed",
                   details={"reset": True})
    return _role(conn, role_id)


@router.delete("/roles/{role_id}", status_code=204, dependencies=[need("users.edit")])
def delete_role(role_id: int, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        before = _role(conn, role_id)
        rights.delete_role(conn, role_id)
        log_change(conn, request, user, "role", role_id, before, None, event="role_deleted")
