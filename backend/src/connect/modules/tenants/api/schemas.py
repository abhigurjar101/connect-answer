"""HTTP schemas for the tenant module."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from connect.modules.tenants.domain.membership import Membership
from connect.modules.tenants.domain.tenant import Tenant


class CreateTenantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(min_length=2, max_length=64)
    healthcare_enabled: bool = False


class AddMembershipRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: UUID
    role: str = Field(min_length=1, max_length=32)


class TenantResponse(BaseModel):
    id: UUID
    name: str
    slug: str
    healthcare_enabled: bool
    created_at: datetime
    code: str
    organization_type: str
    lifecycle_status: str

    @classmethod
    def from_tenant(cls, tenant: Tenant) -> TenantResponse:
        return cls(
            id=tenant.id.value,
            name=tenant.name,
            slug=tenant.slug,
            healthcare_enabled=tenant.healthcare_enabled,
            created_at=tenant.created_at,
            code=tenant.code,
            organization_type=tenant.organization_type,
            lifecycle_status=tenant.lifecycle_status,
        )


class OrganizationTypeResponse(BaseModel):
    value: str
    label: str
    medical: bool


class TenantListResponse(BaseModel):
    items: list[TenantResponse]
    next_cursor: str | None


class MembershipResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    user_id: UUID
    role: str
    created_at: datetime

    @classmethod
    def from_membership(cls, membership: Membership) -> MembershipResponse:
        return cls(
            id=membership.id,
            tenant_id=membership.tenant_id.value,
            user_id=membership.user_id,
            role=membership.role,
            created_at=membership.created_at,
        )
