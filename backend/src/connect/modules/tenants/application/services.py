"""Tenant use cases."""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from connect.modules.tenants.application.commands import AddMembershipCommand, CreateTenantCommand
from connect.modules.tenants.application.ports import MembershipRepository, TenantRepository
from connect.modules.tenants.domain.membership import Membership
from connect.modules.tenants.domain.tenant import (
    Tenant,
    TenantId,
    new_tenant_code,
    validate_name,
    validate_slug,
)
from connect.platform.common.errors import ConflictError, NotFoundError
from connect.platform.common.pagination import Page, page_from
from connect.platform.common.time import utcnow
from connect.platform.messaging.contracts import MEMBERSHIP_ADDED, TENANT_CREATED
from connect.platform.messaging.ports import OutboxWriter


class CreateTenant:
    def __init__(
        self,
        tenants: TenantRepository,
        outbox: OutboxWriter,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._tenants = tenants
        self._outbox = outbox
        self._clock = clock or utcnow

    async def execute(self, command: CreateTenantCommand) -> Tenant:
        name = validate_name(command.name)
        slug = validate_slug(command.slug)
        if await self._tenants.get_by_slug(slug) is not None:
            raise ConflictError("slug already exists")
        now = self._clock()
        tenant = Tenant(
            id=TenantId.new(),
            name=name,
            slug=slug,
            healthcare_enabled=command.healthcare_enabled,
            created_at=now,
            updated_at=now,
            code=new_tenant_code(),
            organization_type="other_healthcare" if command.healthcare_enabled else "business",
            lifecycle_status="active",
        )
        await self._tenants.add(tenant)
        self._outbox.append(
            tenant_id=tenant.id.value,
            event_type=TENANT_CREATED.type,
            payload={
                "tenant_id": str(tenant.id.value),
                "slug": tenant.slug,
                "healthcare_enabled": tenant.healthcare_enabled,
            },
            occurred_at=now,
        )
        return tenant


class GetTenant:
    def __init__(self, tenants: TenantRepository) -> None:
        self._tenants = tenants

    async def execute(self, tenant_id: UUID) -> Tenant:
        tenant = await self._tenants.get(TenantId(tenant_id))
        if tenant is None:
            raise NotFoundError("tenant not found")
        return tenant


class ListTenants:
    def __init__(self, tenants: TenantRepository) -> None:
        self._tenants = tenants

    async def execute(
        self,
        *,
        tenant_ids: frozenset[UUID] | None,
        limit: int,
        cursor: UUID | None,
    ) -> Page[Tenant]:
        window = await self._tenants.list_window(tenant_ids=tenant_ids, limit=limit, cursor=cursor)
        return page_from(window, limit=limit, cursor_of=lambda tenant: str(tenant.id.value))


class AddMembership:
    def __init__(
        self,
        tenants: TenantRepository,
        memberships: MembershipRepository,
        outbox: OutboxWriter,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._tenants = tenants
        self._memberships = memberships
        self._outbox = outbox
        self._clock = clock or utcnow

    async def execute(self, command: AddMembershipCommand) -> Membership:
        tenant_id = TenantId(command.tenant_id)
        if await self._tenants.get(tenant_id) is None:
            raise NotFoundError("tenant not found")
        if await self._memberships.get_by_user(tenant_id, command.user_id) is not None:
            raise ConflictError("membership already exists")
        now = self._clock()
        membership = Membership.create(
            tenant_id=tenant_id,
            user_id=command.user_id,
            role=command.role,
            created_at=now,
        )
        await self._memberships.add(membership)
        self._outbox.append(
            tenant_id=tenant_id.value,
            event_type=MEMBERSHIP_ADDED.type,
            payload={
                "tenant_id": str(tenant_id.value),
                "user_id": str(membership.user_id),
                "role": membership.role,
            },
            occurred_at=now,
        )
        return membership
