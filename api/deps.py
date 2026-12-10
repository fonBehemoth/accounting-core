from collections.abc import Iterator

import psycopg
from fastapi import Depends, HTTPException, Request

from core import users

SESSION_COOKIE = "session"


def get_conn(request: Request) -> Iterator[psycopg.Connection]:
    """Соединение с базой на время одного запроса."""
    with request.app.state.pool.connection() as conn:
        yield conn


def current_user(request: Request, conn=Depends(get_conn)) -> dict:
    """Пользователь запроса. Без входа — 401; в режиме разработки — администратор без пароля.

    Пока пользователь не сменил выданный администратором пароль, работать нельзя (403).
    """
    user = users.session_user(conn, request.cookies.get(SESSION_COOKIE))
    if user is None and request.app.state.dev_autologin:
        user = users.dev_user(conn)
    if user is None:
        raise HTTPException(status_code=401, detail={
            "error": "not_logged_in", "message": "Войдите в программу"})
    if user["must_change_password"]:
        raise HTTPException(status_code=403, detail={
            "error": "must_change_password", "message": "Смените пароль, выданный администратором"})
    request.state.user = user
    return user


def admin_user(user=Depends(current_user)) -> dict:
    if not user["is_admin"]:
        raise HTTPException(status_code=403, detail={
            "error": "forbidden", "message": "Нет права управлять пользователями. Обратитесь к администратору"})
    return user
