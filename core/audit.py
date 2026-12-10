"""История изменений (позиция 4, шаг 5): кто, когда, что сделал, «было → стало».

Правила (Андрей 10.12.2026; формат согласован с разделом «Защита программы»):
- история всегда включена и только дополняется (UPDATE/DELETE/TRUNCATE запрещены триггерами);
- запись делается в той же транзакции, что и изменение: откат изменения откатывает и запись;
- details — детерминированный JSON: суммы и количества строками Decimal, даты ISO;
  изменения — список {"field", "old", "new"}, строки документов — {"line", "field", "old", "new"},
  добавленные и удалённые строки — {"line", "added"} / {"line", "removed"};
- ядро не знает, кто работает: «кто» (actor) передаёт вызывающий блок (api).
"""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from psycopg.types.json import Jsonb


@dataclass(frozen=True)
class Actor:
    """Кто действует: пользователь и адрес компьютера. id=None — сама программа."""
    id: int | None
    login: str | None
    addr: str | None = None


SYSTEM = Actor(None, None)


def _plain(value):
    """Значение для JSON без потери точности: Decimal и даты — строками."""
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")  # 10.000 и 10 — одно и то же значение
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [_plain(v) for v in value]
        return sorted(items, key=str) if isinstance(value, (set, frozenset)) else items
    return value


def record(conn, actor: Actor, event: str, *, object_kind: str | None = None, object_id: int | None = None,
           object_name: str | None = None, organization_id: int | None = None, closed_period: bool = False,
           details: dict | None = None) -> None:
    conn.execute(
        "INSERT INTO audit_log (user_id, user_login, client_addr, event, object_kind, object_id, object_name, "
        "organization_id, closed_period, details) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (actor.id, actor.login, actor.addr, event, object_kind, object_id, object_name, organization_id,
         closed_period, Jsonb(_plain(details or {}))))


def diff(before: dict, after: dict, fields) -> list[dict]:
    """Изменённые поля: [{"field", "old", "new"}]."""
    return [{"field": f, "old": _plain(before.get(f)), "new": _plain(after.get(f))}
            for f in fields if _plain(before.get(f)) != _plain(after.get(f))]


DOC_FIELDS = ("doc_date", "warehouse_id", "counterparty_id", "currency_id", "prices_include_vat",
              "supplier_doc_number", "supplier_doc_date", "number", "amount", "vat_amount", "posted")
LINE_FIELDS = ("product_id", "quantity", "price", "old_price", "vat_rate_id", "amount", "vat_amount")


def document_changes(before: dict, after: dict) -> list[dict]:
    """Изменения документа: шапка и строки (по номеру строки)."""
    changes = diff(before, after, DOC_FIELDS)
    old = {ln["line_no"]: ln for ln in before.get("lines", [])}
    new = {ln["line_no"]: ln for ln in after.get("lines", [])}
    for n in sorted(old.keys() | new.keys()):
        if n not in new:
            changes.append({"line": n, "removed": _plain({f: old[n].get(f) for f in LINE_FIELDS})})
        elif n not in old:
            changes.append({"line": n, "added": _plain({f: new[n].get(f) for f in LINE_FIELDS})})
        else:
            changes += [{"line": n, **c} for c in diff(old[n], new[n], LINE_FIELDS)]
    return changes


def list_events(conn, *, object_kind: str | None = None, object_id: int | None = None,
                user_id: int | None = None, start: date | None = None, end: date | None = None,
                limit: int = 500) -> list[dict]:
    """События истории, новые сверху."""
    return conn.execute(
        """
        SELECT id, at, user_id, user_login, client_addr, event, object_kind, object_id, object_name,
               organization_id, closed_period, details
        FROM audit_log
        WHERE (%(kind)s::varchar IS NULL OR object_kind = %(kind)s)
          AND (%(oid)s::bigint IS NULL OR object_id = %(oid)s)
          AND (%(uid)s::bigint IS NULL OR user_id = %(uid)s)
          AND (%(start)s::date IS NULL OR at >= %(start)s::date)
          AND (%(end)s::date IS NULL OR at < %(end)s::date + 1)
        ORDER BY id DESC LIMIT %(limit)s
        """,
        {"kind": object_kind, "oid": object_id, "uid": user_id, "start": start, "end": end, "limit": limit},
    ).fetchall()


def document_event(conn, actor: Actor, event: str, before: dict | None, after: dict | None,
                   details: dict | None = None) -> None:
    """Событие документа. before/after — документ до и после (get_document); для создания
    before=None, для удаления after=None. Изменения считаются сами."""
    from .documents import DOC_TYPES
    doc = after or before
    closed = conn.execute("SELECT closed_until FROM catalog_organization WHERE id = %s",
                          (doc["organization_id"],)).fetchone()["closed_until"]
    days = {d["doc_day"] for d in (before, after) if d}
    changes = document_changes(before or {}, after or {}) if before is not None or after is not None else []
    if event in ("doc_posted", "doc_unposted", "doc_marked", "doc_unmarked", "doc_deleted", "doc_moved"):
        changes = [c for c in changes if c.get("field") in ("posted", "number")] if after else []
    record(conn, actor, event, object_kind="document", object_id=doc["id"],
           object_name=f"{DOC_TYPES[doc['doc_type']]} {doc['number']}", organization_id=doc["organization_id"],
           closed_period=closed is not None and any(d <= closed for d in days),
           details={**(details or {}), **({"changes": changes} if changes else {})})
