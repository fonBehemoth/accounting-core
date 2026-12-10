"""Подтверждение опасных действий владельцем: отправка, список, подтверждение, отклонение."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from core import approvals, audit, organizations as orgs, rights, users

from ..deps import actor, current_user, get_conn, log_change

router = APIRouter(tags=["Подтверждение владельцем"])

_EVENTS = {"access": "access_changed", "role": "role_changed", "closed_until": "closed_until_changed",
           "password_reset": "password_reset", "domain_login": "login_kind_changed",
           "domain_settings": "domain_settings_changed"}


def _snapshot(conn, kind: str, target_id: int) -> tuple[str, str, dict, int | None]:
    """(вид объекта, название, состояние, организация) — для «было → стало» в истории."""
    if kind in ("access", "password_reset", "domain_login"):
        u = users.get_user(conn, target_id)
        state = {k: u[k] for k in ("roles", "overrides", "organizations", "warehouses")} if kind == "access" \
            else {"auth_kind": u["auth_kind"]}
        return "user", u["full_name"], state, None
    if kind == "domain_settings":
        from core import domain
        return "settings", "Вход через домен", domain.get_settings(conn) or {"url": None}, None
    if kind == "role":
        r = next(r for r in rights.list_roles(conn) if r["id"] == target_id)
        return "role", r["name"], {"name": r["name"], "rights": r["rights"]}, None
    o = orgs.get_organization(conn, target_id)
    return "organization", o["name"], {"closed_until": o["closed_until"]}, target_id


def apply_logged(conn, request: Request, who: dict, kind: str, target_id: int, payload: dict,
                 approved: dict | None = None) -> None:
    """Применить изменение и записать в историю «было → стало» (от имени автора изменения)."""
    obj, _, before, org = _snapshot(conn, kind, target_id)
    approvals.apply(conn, kind, target_id, payload)
    _, name, after, _ = _snapshot(conn, kind, target_id)
    details = {"approval_id": approved["id"], "approved_by": approved["by"]} if approved else {}
    log_change(conn, request, who, obj, target_id, before, after, event=_EVENTS[kind], name=name,
               organization_id=org, details=details)


def submit(conn, request: Request, user: dict, kind: str, target_id: int, payload: dict, summary: str):
    """Владелец — применяется сразу (возвращает None). Иначе — ждёт подтверждения: ответ 202."""
    with conn.transaction():
        if not approvals.needs_approval(conn, user["id"]):
            apply_logged(conn, request, user, kind, target_id, payload)
            return None
        change_id = approvals.request(conn, user["id"], kind, target_id, payload, summary)
        obj, name, _, org = _snapshot(conn, kind, target_id)
        audit.record(conn, actor(request, user), "approval_requested", object_kind=obj, object_id=target_id,
                     object_name=name, organization_id=org,
                     details={"approval_id": change_id, "kind": kind, "summary": summary,
                              "payload": {k: v for k, v in payload.items() if k != "password_hash"}})
    return JSONResponse(status_code=202, content={
        "pending": True, "approval_id": change_id,
        "message": f"Изменение «{summary}» отправлено владельцу на подтверждение. Оно вступит в силу после подтверждения."})


class Change(BaseModel):
    id: int
    created_at: object
    kind: str
    target_id: int
    summary: str
    status: str
    requested_by: int
    requested_by_name: str
    decided_by_name: str | None
    decided_at: object | None
    reason: str | None


class RejectIn(BaseModel):
    reason: str = ""


@router.get("/approvals", response_model=list[Change])
def list_changes(conn=Depends(get_conn), user=Depends(current_user)):
    """Владельцу — все изменения; остальным — свои."""
    is_owner = users.owner_id(conn) == user["id"]
    return approvals.list_changes(conn, requested_by=None if is_owner else user["id"])


@router.post("/approvals/{change_id}/approve", response_model=Change)
def approve(change_id: int, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        row = approvals._lock_pending(conn, change_id)
        if users.owner_id(conn) != user["id"]:
            raise approvals.ApprovalError("Подтверждать изменения может только владелец")
        author = users.get_user(conn, row["requested_by"])
        apply_logged(conn, request, author, row["kind"], row["target_id"], row["payload"],
                     approved={"id": change_id, "by": user["login"]})
        conn.execute("UPDATE pending_change SET status = 'approved', decided_by = %s, decided_at = now() "
                     "WHERE id = %s", (user["id"], change_id))
        audit.record(conn, actor(request, user), "approved", object_kind="approval", object_id=change_id,
                     object_name=row["summary"], details={"kind": row["kind"], "requested_by": author["login"]})
    return next(c for c in approvals.list_changes(conn) if c["id"] == change_id)


@router.post("/approvals/{change_id}/reject", response_model=Change)
def reject(change_id: int, body: RejectIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        row = approvals.reject(conn, change_id, user["id"], body.reason)
        audit.record(conn, actor(request, user), "rejected" if row["status"] == "rejected" else "approval_cancelled",
                     object_kind="approval", object_id=change_id, object_name=row["summary"],
                     details={"kind": row["kind"], "reason": body.reason})
    return next(c for c in approvals.list_changes(conn) if c["id"] == change_id)


@router.post("/users/{user_id}/make-owner", status_code=204)
def make_owner(user_id: int, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    """Владелец передаёт звание другому пользователю."""
    with conn.transaction():
        users.transfer_owner(conn, user["id"], user_id)
        audit.record(conn, actor(request, user), "owner_transferred", object_kind="user", object_id=user_id,
                     object_name=users.get_user(conn, user_id)["full_name"])
