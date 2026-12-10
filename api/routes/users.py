"""Пользователи, роли и права."""
from fastapi import APIRouter, Depends

from core import rights, users

from ..deps import get_conn, need
from ..schemas import PasswordReset, Right, Role, RoleIn, RoleUpdate, User, UserAccess, UserIn, UserUpdate

router = APIRouter(tags=["Пользователи и права"])


@router.get("/users", response_model=list[User], dependencies=[need("users.view")])
def list_users(conn=Depends(get_conn)):
    return users.list_users(conn)


@router.post("/users", response_model=User, status_code=201, dependencies=[need("users.edit")])
def create_user(body: UserIn, conn=Depends(get_conn)):
    uid = users.create_user(conn, body.login, body.full_name, body.password, roles=body.roles)
    return users.get_user(conn, uid)


@router.put("/users/{user_id}", response_model=User, dependencies=[need("users.edit")])
def update_user(user_id: int, body: UserUpdate, conn=Depends(get_conn)):
    users.update_user(conn, user_id, full_name=body.full_name, blocked=body.blocked)
    return users.get_user(conn, user_id)


@router.put("/users/{user_id}/access", response_model=User, dependencies=[need("users.edit")])
def set_access(user_id: int, body: UserAccess, conn=Depends(get_conn)):
    """Роли, личные исключения, доступные организации и склады (переданное заменяется целиком;
    пустой список организаций или складов — все)."""
    users.get_user(conn, user_id)
    with conn.transaction():
        rights.set_user_access(conn, user_id, roles=body.roles, overrides=body.overrides)
        rights.set_user_scope(conn, user_id, organizations=body.organizations, warehouses=body.warehouses)
    return users.get_user(conn, user_id)


@router.post("/users/{user_id}/password", response_model=User, dependencies=[need("users.edit")])
def reset_password(user_id: int, body: PasswordReset, conn=Depends(get_conn)):
    """Новый пароль от администратора; при входе пользователь обязан его сменить."""
    users.reset_password(conn, user_id, body.password)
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
    return next(r for r in rights.list_roles(conn) if r["id"] == rid)


@router.post("/roles", response_model=Role, status_code=201, dependencies=[need("users.edit")])
def create_role(body: RoleIn, conn=Depends(get_conn)):
    return _role(conn, rights.create_role(conn, body.name, body.rights, body.description))


@router.put("/roles/{role_id}", response_model=Role, dependencies=[need("users.edit")])
def update_role(role_id: int, body: RoleUpdate, conn=Depends(get_conn)):
    rights.update_role(conn, role_id, name=body.name, rights=body.rights, description=body.description)
    return _role(conn, role_id)


@router.post("/roles/{role_id}/reset", response_model=Role, dependencies=[need("users.edit")])
def reset_role(role_id: int, conn=Depends(get_conn)):
    """«Вернуть как было» для готовой роли."""
    rights.reset_role(conn, role_id)
    return _role(conn, role_id)


@router.delete("/roles/{role_id}", status_code=204, dependencies=[need("users.edit")])
def delete_role(role_id: int, conn=Depends(get_conn)):
    rights.delete_role(conn, role_id)
