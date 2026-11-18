"""Ports the tenant use cases depend on."""

from collections.abc import Sequence
from typing import Protocol
from uuid import UUID

from connect.modules.tenants.domain.membership import Membership
from connect.modules.tenants.domain.tenant import Tenant, TenantId


class TenantRepository(Protocol):
    async def add(self, tenant: Tenant) -> None: ...

    async def get(self, tenant_id: TenantId) -> Tenant | None: ...

    async def get_by_slug(self, slug: str) -> Tenant | None: ...

    async def list_window(
        self,
        *,
        tenant_ids: frozenset[UUID] | None,
        limit: int,
        cursor: UUID | None,
    ) -> Sequence[Tenant]: ...


class MembershipRepository(Protocol):
    async def add(self, membership: Membership) -> None: ...

    async def get_by_user(self, tenant_id: TenantId, user_id: UUID) -> Membership | None: ...
