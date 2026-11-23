"""In-memory ports for tenant use case tests."""

from datetime import datetime
from uuid import UUID

from connect.modules.tenants.domain.membership import Membership
from connect.modules.tenants.domain.tenant import Tenant, TenantId
from connect.platform.common.errors import ConflictError
from connect.platform.common.ids import new_id
from connect.platform.messaging.ports import OutboxWriter


class MemoryOutbox:
    def __init__(self) -> None:
        self.events: list[tuple[UUID | None, str, dict[str, object]]] = []

    def append(
        self,
        *,
        tenant_id: UUID | None,
        event_type: str,
        payload: object,
        occurred_at: datetime,
    ) -> UUID:
        del occurred_at
        copied = dict(payload) if isinstance(payload, dict) else {}
        self.events.append((tenant_id, event_type, copied))
        return new_id()


class MemoryTenants:
    def __init__(self) -> None:
        self.rows: dict[UUID, Tenant] = {}

    async def add(self, tenant: Tenant) -> None:
        if any(item.slug == tenant.slug for item in self.rows.values()):
            raise ConflictError("slug already exists")
        self.rows[tenant.id.value] = tenant

    async def get(self, tenant_id: TenantId) -> Tenant | None:
        return self.rows.get(tenant_id.value)

    async def get_by_slug(self, slug: str) -> Tenant | None:
        return next((item for item in self.rows.values() if item.slug == slug), None)

    async def list_window(
        self,
        *,
        tenant_ids: frozenset[UUID] | None,
        limit: int,
        cursor: UUID | None,
    ) -> list[Tenant]:
        items = list(self.rows.values())
        if tenant_ids is not None:
            items = [item for item in items if item.id.value in tenant_ids]
        items.sort(key=lambda item: (item.created_at, item.id.value))
        if cursor is not None:
            current = self.rows.get(cursor)
            if current is not None:
                key = (current.created_at, current.id.value)
                items = [item for item in items if (item.created_at, item.id.value) > key]
        return items[: limit + 1]


class MemoryMemberships:
    def __init__(self) -> None:
        self.rows: list[Membership] = []

    async def add(self, membership: Membership) -> None:
        if await self.get_by_user(membership.tenant_id, membership.user_id) is not None:
            raise ConflictError("membership already exists")
        self.rows.append(membership)

    async def get_by_user(self, tenant_id: TenantId, user_id: UUID) -> Membership | None:
        return next(
            (item for item in self.rows if item.tenant_id == tenant_id and item.user_id == user_id),
            None,
        )


def assert_outbox(outbox: OutboxWriter) -> MemoryOutbox:
    if not isinstance(outbox, MemoryOutbox):
        raise TypeError("expected the in-memory outbox")
    return outbox
