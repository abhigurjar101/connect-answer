"""Ports the tenant use cases depend on."""

from collections.abc import Sequence
from typing import Protocol
from uuid import UUID

from connect.modules.tenants.domain.membership import Membership
from connect.modules.tenants.domain.tenant import Tenant, TenantId


class TenantRepository(Protocol):
    def add(self, tenant: Tenant) -> None: ...

    def get(self, tenant_id: TenantId) -> Tenant | None: ...

    def get_by_slug(self, slug: str) -> Tenant | None: ...

    def list_window(
        self,
        *,
        tenant_ids: frozenset[UUID] | None,
        limit: int,
        cursor: UUID | None,
    ) -> Sequence[Tenant]: ...


class MembershipRepository(Protocol):
    def add(self, membership: Membership) -> None: ...

    def get_by_user(self, tenant_id: TenantId, user_id: UUID) -> Membership | None: ...
