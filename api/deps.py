from collections.abc import Iterator

import psycopg
from fastapi import Depends, HTTPException, Request

from core import audit, rights, users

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
    resolve_access(conn, user)
    if user["viewing_as"] and request.method != "GET":
        raise HTTPException(status_code=403, detail={
            "error": "view_only", "message": f"Вы смотрите программу глазами пользователя "
            f"{user['viewing_as']['full_name']}: изменять ничего нельзя. Закончите просмотр, чтобы работать"})
    request.state.user = user
    return user


def resolve_access(conn, user: dict) -> dict:
    """Права и доступ пользователя; в режиме «глазами пользователя» — общие с тем, кого смотрят."""
    target = user.get("view_as")
    if target and "users.view" in rights.effective_rights(conn, user["id"]):  # право могли отнять
        user["rights"], user["scope"] = rights.view_as(conn, user["id"], target)
        t = users.get_user(conn, target)
        user["viewing_as"] = {"id": t["id"], "full_name": t["full_name"]}
    else:
        user["rights"] = rights.effective_rights(conn, user["id"])
        user["scope"] = rights.user_scope(conn, user["id"])
        user["viewing_as"] = None
    return user


def need(right: str):
    """Зависимость маршрута: у пользователя должно быть право right (например, "products.edit")."""
    def check(user=Depends(current_user)) -> dict:
        rights.require(user["rights"], right)
        return user
    return Depends(check)


def actor(request: Request, user: dict | None) -> audit.Actor:
    """Кто действует — для истории изменений."""
    addr = request.client.host if request.client else None
    return audit.Actor(user["id"], user["login"], addr) if user else audit.Actor(None, None, addr)


_SKIP = {"id", "deletion_mark", "has_documents", "last_rate", "last_rate_date"}


def log_change(conn, request: Request, user: dict, kind: str, obj_id: int | None, before: dict | None,
               after: dict | None, *, event: str | None = None, name: str | None = None,
               organization_id: int | None = None, details: dict | None = None) -> None:
    """Запись истории для справочников и настроек: создание или «было → стало».
    Вызывать в той же транзакции, что и изменение."""
    sample = after or before or {}
    changes = audit.diff(before or {}, after or {}, [k for k in sample if k not in _SKIP])
    audit.record(conn, actor(request, user), event or ("catalog_created" if before is None else "catalog_changed"),
                 object_kind=kind, object_id=obj_id, object_name=name or sample.get("name"),
                 organization_id=organization_id, details={**(details or {}), "changes": changes})
