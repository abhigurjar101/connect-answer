"""Tenant HTTP routes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from connect.modules.tenants.api.dependencies import TenantHandlers, get_handlers
from connect.modules.tenants.api.schemas import (
    AddMembershipRequest,
    CreateTenantRequest,
    MembershipResponse,
    OrganizationTypeResponse,
    TenantListResponse,
    TenantResponse,
)
from connect.modules.tenants.application.commands import AddMembershipCommand, CreateTenantCommand
from connect.modules.tenants.domain.tenant import ORGANIZATION_TYPE_LABELS, is_medical
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import ValidationError
from connect.platform.security.policies import require_staff, require_tenant_access

router = APIRouter(prefix="/tenants", tags=["tenants"])


def _limit(limit: int) -> int:
    if limit < 1 or limit > 100:
        raise ValidationError("limit must be from 1 to 100")
    return limit


@router.get("/organization-types")
def organization_types() -> list[OrganizationTypeResponse]:
    """The choices on the registration form. Public: it lists no tenant."""
    return [
        OrganizationTypeResponse(value=value, label=label, medical=is_medical(value))
        for value, label in ORGANIZATION_TYPE_LABELS.items()
    ]


@router.get("")
async def list_tenants(
    principal: Annotated[Principal, Depends(get_principal)],
    handlers: Annotated[TenantHandlers, Depends(get_handlers)],
    limit: Annotated[int, Query()] = 50,
    cursor: Annotated[UUID | None, Query()] = None,
) -> TenantListResponse:
    page = await handlers.list_tenants.execute(
        tenant_ids=None if principal.kind == "staff" else principal.tenant_ids,
        limit=_limit(limit),
        cursor=cursor,
    )
    return TenantListResponse(
        items=[TenantResponse.from_tenant(tenant) for tenant in page.items],
        next_cursor=page.next_cursor,
    )


@router.post("", status_code=201)
async def create_tenant(
    body: CreateTenantRequest,
    principal: Annotated[Principal, Depends(get_principal)],
    handlers: Annotated[TenantHandlers, Depends(get_handlers)],
) -> TenantResponse:
    require_staff(principal)
    tenant = await handlers.create_tenant.execute(
        CreateTenantCommand(
            name=body.name,
            slug=body.slug,
            healthcare_enabled=body.healthcare_enabled,
        )
    )
    return TenantResponse.from_tenant(tenant)


@router.get("/{tenant_id}")
async def get_tenant(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    handlers: Annotated[TenantHandlers, Depends(get_handlers)],
) -> TenantResponse:
    require_tenant_access(principal, tenant_id)
    return TenantResponse.from_tenant(await handlers.get_tenant.execute(tenant_id))


@router.post("/{tenant_id}/memberships", status_code=201)
async def add_membership(
    tenant_id: UUID,
    body: AddMembershipRequest,
    principal: Annotated[Principal, Depends(get_principal)],
    handlers: Annotated[TenantHandlers, Depends(get_handlers)],
) -> MembershipResponse:
    require_staff(principal)
    membership = await handlers.add_membership.execute(
        AddMembershipCommand(tenant_id=tenant_id, user_id=body.user_id, role=body.role)
    )
    return MembershipResponse.from_membership(membership)
