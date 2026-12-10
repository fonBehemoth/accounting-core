"""Вход, выход, первый запуск, смена своего пароля."""
from fastapi import APIRouter, Depends, Request, Response

from core import rights, users

from ..deps import SESSION_COOKIE, get_conn
from ..schemas import AuthState, LoginIn, PasswordChange, SetupIn

router = APIRouter(prefix="/auth", tags=["Вход"])


def _set_cookie(response: Response, token: str) -> None:
    # HttpOnly — ключ сеанса недоступен скриптам страницы; Strict — не уходит с чужих сайтов.
    response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="strict", path="/")


def _state(request: Request, conn, user) -> dict:
    if user is not None:
        user["rights"] = sorted(rights.effective_rights(conn, user["id"]))
    return {"setup_needed": not request.app.state.dev_autologin and not users.has_users(conn),
            "dev_mode": request.app.state.dev_autologin, "user": user}


@router.get("/state", response_model=AuthState)
def state(request: Request, conn=Depends(get_conn)):
    """Кто вошёл (или null), нужна ли настройка первого администратора, включён ли режим разработки."""
    user = users.session_user(conn, request.cookies.get(SESSION_COOKIE))
    if user is None and request.app.state.dev_autologin:
        user = users.dev_user(conn)
    return _state(request, conn, user)


@router.post("/setup", response_model=AuthState)
def setup(body: SetupIn, request: Request, response: Response, conn=Depends(get_conn)):
    """Первый запуск: создать администратора и сразу войти."""
    uid = users.setup_first_admin(conn, body.login, body.full_name, body.password)
    _set_cookie(response, users.create_session(conn, uid))
    return _state(request, conn, users.get_user(conn, uid))


@router.post("/login", response_model=AuthState)
def login(body: LoginIn, request: Request, response: Response, conn=Depends(get_conn)):
    user = users.authenticate(conn, body.login, body.password)
    _set_cookie(response, users.create_session(conn, user["id"]))
    return _state(request, conn, user)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, conn=Depends(get_conn)):
    users.end_session(conn, request.cookies.get(SESSION_COOKIE))
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.post("/password", response_model=AuthState)
def change_password(body: PasswordChange, request: Request, conn=Depends(get_conn)):
    """Смена своего пароля. Доступна и тому, кто обязан сменить пароль после сброса."""
    user = users.session_user(conn, request.cookies.get(SESSION_COOKIE))
    if user is None and request.app.state.dev_autologin:
        user = users.dev_user(conn)
    if user is None:
        raise users.AuthError("Войдите в программу")
    users.change_own_password(conn, user["id"], body.old_password, body.new_password)
    return _state(request, conn, users.get_user(conn, user["id"]))
