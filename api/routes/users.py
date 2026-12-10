"""Справочник «Пользователи». Только для администратора."""
from fastapi import APIRouter, Depends

from core import users

from ..deps import admin_user, get_conn
from ..schemas import PasswordReset, User, UserIn, UserUpdate

router = APIRouter(prefix="/users", tags=["Пользователи"], dependencies=[Depends(admin_user)])


@router.get("", response_model=list[User])
def list_users(conn=Depends(get_conn)):
    return users.list_users(conn)


@router.post("", response_model=User, status_code=201)
def create_user(body: UserIn, conn=Depends(get_conn)):
    uid = users.create_user(conn, body.login, body.full_name, body.password, is_admin=body.is_admin)
    return users.get_user(conn, uid)


@router.put("/{user_id}", response_model=User)
def update_user(user_id: int, body: UserUpdate, conn=Depends(get_conn)):
    users.update_user(conn, user_id, full_name=body.full_name, is_admin=body.is_admin, blocked=body.blocked)
    return users.get_user(conn, user_id)


@router.post("/{user_id}/password", response_model=User)
def reset_password(user_id: int, body: PasswordReset, conn=Depends(get_conn)):
    """Новый пароль от администратора; при входе пользователь обязан его сменить."""
    users.reset_password(conn, user_id, body.password)
    return users.get_user(conn, user_id)
