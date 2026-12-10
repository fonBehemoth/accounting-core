"""Подтверждение опасных действий владельцем (требование раздела «Защита программы»,
Андрей 10.12.2026).

Опасные действия: права и роли пользователя (включая роли нового пользователя), доступ по
организациям и складам, права роли, дата запрета изменения, сброс пароля, перевод на вход
паролем Windows и адрес контроллера домена (подменив его, можно войти под любым доменным логином). Если их делает
не владелец, изменение не применяется, а ждёт подтверждения владельца (pending_change);
владелец подтверждает или отклоняет, автор может отозвать. Действия самого владельца
применяются сразу — подтверждать их некому (Андрей 10.12.2026: владелец — первый пользователь).
Пароль в ожидающем изменении хранится только как хеш.
"""
from psycopg.types.json import Jsonb

from . import organizations, rights, users
from .errors import AccountingError

KINDS = {"access": "права пользователя", "role": "права роли", "closed_until": "дата запрета изменения",
         "password_reset": "сброс пароля", "domain_login": "вход паролем Windows",
         "domain_settings": "настройки входа через домен"}


class ApprovalError(AccountingError):
    """Ошибка подтверждения."""


def needs_approval(conn, user_id: int) -> bool:
    return users.owner_id(conn) not in (None, user_id)


def request(conn, requested_by: int, kind: str, target_id: int, payload: dict, summary: str) -> int:
    if kind not in KINDS:
        raise ApprovalError(f"Неизвестный вид изменения: {kind}")
    return conn.execute(
        "INSERT INTO pending_change (requested_by, kind, target_id, payload, summary) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (requested_by, kind, target_id, Jsonb(payload), summary)).fetchone()["id"]


def list_changes(conn, *, status: str | None = None, requested_by: int | None = None) -> list[dict]:
    return conn.execute(
        """
        SELECT p.id, p.created_at, p.kind, p.target_id, p.summary, p.status, p.decided_at, p.reason,
               p.requested_by, r.full_name AS requested_by_name, d.full_name AS decided_by_name
        FROM pending_change p JOIN app_user r ON r.id = p.requested_by
        LEFT JOIN app_user d ON d.id = p.decided_by
        WHERE (%(st)s::varchar IS NULL OR p.status = %(st)s)
          AND (%(by)s::bigint IS NULL OR p.requested_by = %(by)s)
        ORDER BY p.id DESC LIMIT 200
        """, {"st": status, "by": requested_by}).fetchall()


def _lock_pending(conn, change_id: int) -> dict:
    row = conn.execute("SELECT * FROM pending_change WHERE id = %s FOR UPDATE", (change_id,)).fetchone()
    if row is None:
        raise ApprovalError(f"Изменение {change_id} не найдено")
    if row["status"] != "pending":
        raise ApprovalError("Это изменение уже рассмотрено или отозвано")
    return row


def apply(conn, kind: str, target_id: int, payload: dict) -> None:
    """Применяет изменение (сразу — для владельца, или после подтверждения)."""
    if kind == "access":
        rights.set_user_access(conn, target_id, roles=payload.get("roles"), overrides=payload.get("overrides"))
        rights.set_user_scope(conn, target_id, organizations=payload.get("organizations"),
                              warehouses=payload.get("warehouses"))
    elif kind == "role":
        if payload.get("reset"):
            rights.reset_role(conn, target_id)
        else:
            rights.update_role(conn, target_id, name=payload.get("name"), rights=payload.get("rights"),
                               description=payload.get("description"))
    elif kind == "closed_until":
        from datetime import date
        value = payload.get("closed_until")
        organizations.set_closed_until(conn, target_id, date.fromisoformat(value) if value else None)
    elif kind == "password_reset":
        users.reset_password(conn, target_id, password_hash=payload["password_hash"])
    elif kind == "domain_login":
        users.set_domain_login(conn, target_id)
    elif kind == "domain_settings":
        from . import domain
        domain.set_settings(conn, payload.get("settings"))


def approve(conn, change_id: int, owner: int) -> dict:
    """Владелец подтверждает: изменение применяется. Возвращает запись изменения."""
    with conn.transaction():
        if users.owner_id(conn) != owner:
            raise ApprovalError("Подтверждать изменения может только владелец")
        row = _lock_pending(conn, change_id)
        apply(conn, row["kind"], row["target_id"], row["payload"])
        conn.execute("UPDATE pending_change SET status = 'approved', decided_by = %s, decided_at = now() "
                     "WHERE id = %s", (owner, change_id))
    return row


def reject(conn, change_id: int, user_id: int, reason: str = "") -> dict:
    """Владелец отклоняет или автор отзывает."""
    with conn.transaction():
        row = _lock_pending(conn, change_id)
        if users.owner_id(conn) == user_id:
            status = "rejected"
        elif row["requested_by"] == user_id:
            status = "cancelled"
        else:
            raise ApprovalError("Отклонить изменение может владелец, отозвать — тот, кто его предложил")
        conn.execute("UPDATE pending_change SET status = %s, decided_by = %s, decided_at = now(), reason = %s "
                     "WHERE id = %s", (status, user_id, reason or None, change_id))
    return {**row, "status": status}
