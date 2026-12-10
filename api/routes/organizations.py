from fastapi import APIRouter, Depends

from core import organizations as orgs

from ..deps import get_conn
from ..schemas import Organization, OrganizationIn, PrefixSuggestion

router = APIRouter(prefix="/organizations", tags=["Организации"])


@router.get("", response_model=list[Organization])
def list_organizations(conn=Depends(get_conn)):
    return orgs.list_organizations(conn)


@router.get("/suggest-prefix", response_model=PrefixSuggestion)
def suggest_prefix(name: str, exclude_id: int | None = None, conn=Depends(get_conn)):
    """Префикс, который программа предлагает для названия (свободный)."""
    return {"prefix": orgs.suggest_prefix(conn, name, exclude_id)}


@router.post("", response_model=Organization, status_code=201)
def create_organization(body: OrganizationIn, conn=Depends(get_conn)):
    with conn.transaction():
        org_id = orgs.create_organization(conn, body.name, body.prefix)
        if body.vat_payer is not None:
            orgs.set_vat_payer(conn, org_id, body.vat_payer)
        if body.cost_method is not None:
            orgs.set_cost_method(conn, org_id, body.cost_method)
        if body.margin_includes_vat is not None:
            orgs.set_margin_includes_vat(conn, org_id, body.margin_includes_vat)
    return orgs.get_organization(conn, org_id)


@router.put("/{organization_id}", response_model=Organization)
def update_organization(organization_id: int, body: OrganizationIn, conn=Depends(get_conn)):
    current = orgs.get_organization(conn, organization_id)
    with conn.transaction():
        orgs.update_organization(conn, organization_id, body.name, body.prefix or current["prefix"])
        if body.vat_payer is not None:
            orgs.set_vat_payer(conn, organization_id, body.vat_payer)
        if body.cost_method is not None:
            orgs.set_cost_method(conn, organization_id, body.cost_method)
        if body.margin_includes_vat is not None:
            orgs.set_margin_includes_vat(conn, organization_id, body.margin_includes_vat)
    return orgs.get_organization(conn, organization_id)
