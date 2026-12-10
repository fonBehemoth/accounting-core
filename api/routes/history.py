"""История изменений: просмотр (запись — в каждом изменяющем запросе)."""
from datetime import date

from fastapi import APIRouter, Depends

from core import audit, rights

from ..deps import current_user, get_conn, need
from ..schemas import AuditEvent

router = APIRouter(prefix="/history", tags=["История изменений"])


@router.get("", response_model=list[AuditEvent], dependencies=[need("history.view")])
def list_events(object_kind: str | None = None, object_id: int | None = None, user_id: int | None = None,
                start: date | None = None, end: date | None = None, conn=Depends(get_conn),
                user=Depends(current_user)):
    """События, новые сверху (до 500). С ограничением по организациям — только события этих
    организаций и события без организации (вход, пользователи)."""
    rows = audit.list_events(conn, object_kind=object_kind, object_id=object_id, user_id=user_id,
                             start=start, end=end)
    return [r for r in rows if r["organization_id"] is None
            or rights.in_scope(user["scope"], r["organization_id"])]
