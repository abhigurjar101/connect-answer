"""Staff decide which modules each tenant has. Every change needs a reason and writes an
audit entry in the same transaction."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.tenants.application.staff import (
    MAX_PAGE_SIZE,
    TENANT_SORTS,
    AuditLog,
    StaffActor,
    TenantRegistry,
)
from connect.modules.tenants.domain.lifecycle import AuditEntry, clean_reason
from connect.modules.tenants.domain.modules import parse_module
from connect.modules.tenants.domain.tenant import Tenant
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow


class ModuleStore(Protocol):
    def enabled_for(self, tenant_ids: list[UUID]) -> dict[UUID, frozenset[str]]:
        """The modules each of these tenants has. A tenant with none may be left out."""
        ...

    def enable(self, tenant_id: UUID, module: str, *, by: UUID, now: datetime) -> None: ...

    def disable(self, tenant_id: UUID, module: str) -> None: ...


@dataclass(frozen=True, slots=True)
class TenantModules:
    tenant: Tenant
    enabled: frozenset[str]


@dataclass(frozen=True, slots=True)
class ModuleAccessPage:
    items: list[TenantModules]
    total: int


class ModuleDesk:
    def __init__(
        self,
        *,
        tenants: TenantRegistry,
        modules: ModuleStore,
        audit: AuditLog,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._tenants = tenants
        self._modules = modules
        self._audit = audit
        self._clock = clock or utcnow

    def page(
        self,
        actor: StaffActor,
        *,
        status: str | None,
        query: str,
        limit: int,
        offset: int,
        sort: str = "name",
        descending: bool = False,
    ) -> ModuleAccessPage:
        """One page of tenants with the modules each has."""
        actor.require("tenants.read")
        if sort not in TENANT_SORTS:
            raise ValidationError("unknown sort column")
        text = query.strip()
        tenants = self._tenants.search(
            status=status,
            query=text,
            limit=min(max(limit, 1), MAX_PAGE_SIZE),
            offset=max(offset, 0),
            sort=sort,
            descending=descending,
        )
        enabled = self._modules.enabled_for([tenant.id.value for tenant in tenants])
        return ModuleAccessPage(
            items=[
                TenantModules(tenant=tenant, enabled=enabled.get(tenant.id.value, frozenset()))
                for tenant in tenants
            ],
            total=self._tenants.count(status=status, query=text),
        )

    def of(self, actor: StaffActor, tenant_id: UUID) -> TenantModules:
        actor.require("tenants.read")
        return self._read(self._tenant(tenant_id))

    def set(
        self, actor: StaffActor, tenant_id: UUID, *, module: str, enabled: bool, reason: str
    ) -> TenantModules:
        """Turn one module on or off for one tenant. Asking for the state it is already
        in changes nothing and records nothing."""
        actor.require("modules.manage")
        chosen = parse_module(module)
        why = clean_reason(reason)
        tenant = self._tenant(tenant_id)
        if tenant.lifecycle_status == "archived":
            raise ConflictError("this organization is archived")
        current = self._read(tenant)
        if (chosen.key in current.enabled) == enabled:
            return current
        now = self._clock()
        if enabled:
            self._modules.enable(tenant_id, chosen.key, by=actor.user_id, now=now)
        else:
            self._modules.disable(tenant_id, chosen.key)
        self._audit.record(
            AuditEntry(
                id=new_id(),
                occurred_at=now,
                actor_id=actor.user_id,
                actor_email=actor.email,
                action="module.enable" if enabled else "module.disable",
                tenant_id=tenant_id,
                subject=f"{tenant.name} ({tenant.code}): {chosen.name}",
                reason=why,
            )
        )
        return self._read(tenant)

    def _tenant(self, tenant_id: UUID) -> Tenant:
        tenant = self._tenants.get(tenant_id)
        if tenant is None:
            raise NotFoundError("tenant not found")
        return tenant

    def _read(self, tenant: Tenant) -> TenantModules:
        found = self._modules.enabled_for([tenant.id.value])
        return TenantModules(tenant=tenant, enabled=found.get(tenant.id.value, frozenset()))
