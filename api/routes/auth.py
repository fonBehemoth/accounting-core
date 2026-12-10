"""Вход, выход, первый запуск, смена своего пароля."""
from fastapi import APIRouter, Depends, Request, Response

from core import approvals, audit, rights, users

from ..deps import SESSION_COOKIE, actor, get_conn, resolve_access
from ..schemas import AuthState, LoginIn, PasswordChange, SetupIn, ViewAsIn

router = APIRouter(prefix="/auth", tags=["Вход"])


def _set_cookie(request: Request, response: Response, token: str) -> None:
    # HttpOnly — ключ сеанса недоступен скриптам страницы; Strict — не уходит с чужих сайтов;
    # Secure (при HTTPS) — браузер не отправит ключ по незащищённому соединению.
    response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="strict", path="/",
                        secure=request.url.scheme == "https")


def _state(request: Request, conn, user) -> dict:
    pending = 0
    if user is not None:
        resolve_access(conn, user)
        user["rights"] = sorted(user["rights"])
        if user["is_owner"]:
            pending = len(approvals.list_changes(conn, status="pending"))
    return {"pending_approvals": pending, "setup_needed": not request.app.state.dev_autologin and not users.has_users(conn),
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
    with conn.transaction():
        uid = users.setup_first_admin(conn, body.login, body.full_name, body.password)
        user = users.get_user(conn, uid)
        audit.record(conn, actor(request, user), "user_created", object_kind="user", object_id=uid,
                     object_name=user["full_name"], details={"first_user": True, "roles": user["roles"]})
    _set_cookie(request, response, users.create_session(conn, uid))
    return _state(request, conn, users.get_user(conn, uid))


@router.post("/login", response_model=AuthState)
def login(body: LoginIn, request: Request, response: Response, conn=Depends(get_conn)):
    try:
        user = users.authenticate(conn, body.login, body.password,
                                  addr=request.client.host if request.client else None)
    except users.AuthError as e:
        # Неудачный вход: введённый логин (без пароля) и адрес компьютера.
        audit.record(conn, actor(request, None), "login_failed", object_kind="user",
                     details={"login": body.login, "reason": str(e)})
        raise
    audit.record(conn, actor(request, user), "login", object_kind="user", object_id=user["id"],
                 object_name=user["full_name"])
    _set_cookie(request, response, users.create_session(conn, user["id"]))
    return _state(request, conn, user)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, conn=Depends(get_conn)):
    user = users.session_user(conn, request.cookies.get(SESSION_COOKIE))
    if user:
        audit.record(conn, actor(request, user), "logout", object_kind="user", object_id=user["id"],
                     object_name=user["full_name"])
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
    with conn.transaction():
        users.change_own_password(conn, user["id"], body.old_password, body.new_password)
        audit.record(conn, actor(request, user), "password_changed", object_kind="user", object_id=user["id"],
                     object_name=user["full_name"])
    return _state(request, conn, users.get_user(conn, user["id"]))


@router.post("/view-as", response_model=AuthState)
def view_as(body: ViewAsIn, request: Request, response: Response, conn=Depends(get_conn)):
    """«Глазами пользователя»: программа показывается с правами выбранного пользователя (только то,
    что видит и сам смотрящий), изменять ничего нельзя. user_id = null — закончить."""
    token = request.cookies.get(SESSION_COOKIE)
    user = users.session_user(conn, token)
    if user is None and request.app.state.dev_autologin:
        # Режим разработки: заводим сеанс, чтобы было где запомнить просмотр.
        user = users.dev_user(conn)
        token = users.create_session(conn, user["id"])
        _set_cookie(request, response, token)
    if user is None:
        raise users.AuthError("Войдите в программу")
    if body.user_id is not None:
        rights.require(rights.effective_rights(conn, user["id"]), "users.view")
    with conn.transaction():
        users.set_view_as(conn, token, body.user_id)
        target = users.get_user(conn, body.user_id or user["view_as"]) if (body.user_id or user["view_as"]) else None
        if target:
            audit.record(conn, actor(request, user), "view_as_started" if body.user_id else "view_as_ended",
                         object_kind="user", object_id=target["id"], object_name=target["full_name"])
    return _state(request, conn, users.session_user(conn, token))
