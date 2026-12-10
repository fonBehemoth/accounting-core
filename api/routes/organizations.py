from fastapi import APIRouter, Depends, Request

from core import organizations as orgs

from ..deps import current_user, get_conn, log_change, need
from ..schemas import ClosedUntilIn, Organization, OrganizationIn, PrefixSuggestion

router = APIRouter(prefix="/organizations", tags=["Организации"])


@router.get("", response_model=list[Organization], dependencies=[need("organizations.view")])
def list_organizations(conn=Depends(get_conn), user=Depends(current_user)):
    """Только организации, к которым у пользователя есть доступ."""
    allowed = user["scope"]["organizations"]
    return [o for o in orgs.list_organizations(conn) if allowed is None or o["id"] in allowed]


@router.get("/suggest-prefix", response_model=PrefixSuggestion, dependencies=[need("organizations.view")])
def suggest_prefix(name: str, exclude_id: int | None = None, conn=Depends(get_conn)):
    """Префикс, который программа предлагает для названия (свободный)."""
    return {"prefix": orgs.suggest_prefix(conn, name, exclude_id)}


@router.post("", response_model=Organization, status_code=201, dependencies=[need("organizations.edit")])
def create_organization(body: OrganizationIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    with conn.transaction():
        org_id = orgs.create_organization(conn, body.name, body.prefix)
        if body.vat_payer is not None:
            orgs.set_vat_payer(conn, org_id, body.vat_payer)
        if body.cost_method is not None:
            orgs.set_cost_method(conn, org_id, body.cost_method)
        log_change(conn, request, user, "organization", org_id, None, orgs.get_organization(conn, org_id),
                   organization_id=org_id)
    return orgs.get_organization(conn, org_id)


@router.put("/{organization_id}", response_model=Organization, dependencies=[need("organizations.edit")])
def update_organization(organization_id: int, body: OrganizationIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    current = orgs.get_organization(conn, organization_id)
    with conn.transaction():
        orgs.update_organization(conn, organization_id, body.name, body.prefix or current["prefix"])
        if body.vat_payer is not None:
            orgs.set_vat_payer(conn, organization_id, body.vat_payer)
        if body.cost_method is not None:
            orgs.set_cost_method(conn, organization_id, body.cost_method)
        log_change(conn, request, user, "organization", organization_id, current,
                   orgs.get_organization(conn, organization_id), organization_id=organization_id)
    return orgs.get_organization(conn, organization_id)


@router.put("/{organization_id}/closed-until", response_model=Organization,
            dependencies=[need("organizations.edit"), need("special.closed_period")])
def set_closed_until(organization_id: int, body: ClosedUntilIn, request: Request, conn=Depends(get_conn), user=Depends(current_user)):
    """Дата запрета изменения. Ставит и снимает тот, у кого есть право «Изменение в закрытом периоде»."""
    from core import rights
    from .approvals import submit
    rights.require_scope(conn, user["scope"], organization_id)
    org = orgs.get_organization(conn, organization_id)
    value = body.closed_until.isoformat() if body.closed_until else None
    pending = submit(conn, request, user, "closed_until", organization_id, {"closed_until": value},
                     f"дата запрета изменения «{org['name']}»: " + (f"{body.closed_until:%d.%m.%Y}" if body.closed_until else "снять"))
    return pending or orgs.get_organization(conn, organization_id)
