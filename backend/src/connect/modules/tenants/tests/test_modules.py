"""Module access rules: who may change it, what is recorded, and what a client is refused."""

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.tenants.application.modules import ModuleDesk
from connect.modules.tenants.domain.modules import CATALOG, MODULE_KEYS, parse_module
from connect.modules.tenants.domain.tenant import LifecycleStatus
from connect.modules.tenants.tests.setup_fakes import NOW, SetupWorld
from connect.modules.tenants.tests.test_staff import (
    ADMIN,
    REASON,
    SUPPORT,
    MemoryAudit,
    MemoryRegistry,
)
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.security.policies import require_module


class MemoryModules:
    def __init__(self) -> None:
        self.rows: dict[UUID, set[str]] = {}

    def enabled_for(self, tenant_ids: list[UUID]) -> dict[UUID, frozenset[str]]:
        return {key: frozenset(self.rows[key]) for key in tenant_ids if self.rows.get(key)}

    def enabled(self, tenant_id: UUID) -> frozenset[str]:
        return frozenset(self.rows.get(tenant_id, set()))

    def enable(self, tenant_id: UUID, module: str, *, by: UUID, now: datetime) -> None:
        self.rows.setdefault(tenant_id, set()).add(module)

    def disable(self, tenant_id: UUID, module: str) -> None:
        self.rows.get(tenant_id, set()).discard(module)


@dataclass
class Access:
    status: LifecycleStatus = "active"
    world: SetupWorld = field(init=False)
    audit: MemoryAudit = field(default_factory=MemoryAudit)
    modules: MemoryModules = field(default_factory=MemoryModules)

    def __post_init__(self) -> None:
        self.world = SetupWorld(lifecycle_status=self.status)

    @property
    def desk(self) -> ModuleDesk:
        return ModuleDesk(
            tenants=MemoryRegistry(self.world),
            modules=self.modules,
            audit=self.audit,
            clock=lambda: NOW,
        )

    @property
    def tenant_id(self) -> UUID:
        return self.world.tenant_id


def test_the_catalog_has_unique_keys() -> None:
    assert len(MODULE_KEYS) == len(CATALOG)
    assert parse_module(" Calls ").key == "calls"
    with pytest.raises(ValidationError):
        parse_module("payroll")


def test_a_new_tenant_has_no_modules() -> None:
    access = Access()
    page = access.desk.page(SUPPORT, status=None, query="", limit=25, offset=0)
    assert page.total == 1
    assert page.items[0].enabled == frozenset()


def test_turning_a_module_on_records_who_what_when_and_why() -> None:
    access = Access()
    result = access.desk.set(
        ADMIN, access.tenant_id, module="calls", enabled=True, reason=f" {REASON} "
    )
    assert result.enabled == {"calls"}
    entry = access.audit.rows[0]
    assert entry.action == "module.enable"
    assert entry.actor_email == ADMIN.email
    assert entry.tenant_id == access.tenant_id
    assert entry.occurred_at == NOW
    assert entry.reason == REASON
    assert entry.subject == "Example Clinic (CA-7KQ2M9XA): Calls"

    result = access.desk.set(ADMIN, access.tenant_id, module="calls", enabled=False, reason=REASON)
    assert result.enabled == frozenset()
    assert [item.action for item in access.audit.rows] == ["module.enable", "module.disable"]


def test_asking_for_the_state_it_is_already_in_records_nothing() -> None:
    access = Access()
    access.desk.set(ADMIN, access.tenant_id, module="brain", enabled=False, reason=REASON)
    assert access.audit.rows == []
    access.desk.set(ADMIN, access.tenant_id, module="brain", enabled=True, reason=REASON)
    access.desk.set(ADMIN, access.tenant_id, module="brain", enabled=True, reason=REASON)
    assert len(access.audit.rows) == 1


def test_a_read_only_role_can_look_but_not_change() -> None:
    access = Access()
    with pytest.raises(PermissionDeniedError):
        access.desk.set(SUPPORT, access.tenant_id, module="calls", enabled=True, reason=REASON)
    assert access.desk.of(SUPPORT, access.tenant_id).enabled == frozenset()
    assert access.audit.rows == []


def test_a_change_needs_a_reason_a_known_module_and_a_live_tenant() -> None:
    access = Access()
    with pytest.raises(ValidationError):
        access.desk.set(ADMIN, access.tenant_id, module="calls", enabled=True, reason="ok")
    with pytest.raises(ValidationError):
        access.desk.set(ADMIN, access.tenant_id, module="payroll", enabled=True, reason=REASON)
    with pytest.raises(NotFoundError):
        access.desk.set(ADMIN, uuid4(), module="calls", enabled=True, reason=REASON)
    archived = Access(status="archived")
    with pytest.raises(ConflictError):
        archived.desk.set(ADMIN, archived.tenant_id, module="calls", enabled=True, reason=REASON)
    assert access.modules.rows == {}
    assert access.audit.rows == []


def test_a_client_is_refused_a_module_their_tenant_does_not_have() -> None:
    access = Access()
    client = Principal(
        user_id=uuid4(),
        email="owner@example.test",
        kind="client",
        tenant_ids=frozenset({access.tenant_id}),
        roles=frozenset(),
    )
    staff = Principal(
        user_id=uuid4(),
        email="reviewer@connectanswer.test",
        kind="staff",
        tenant_ids=frozenset(),
        roles=frozenset({"Staff"}),
    )
    with pytest.raises(PermissionDeniedError):
        require_module(client, access.modules, access.tenant_id, "calls")
    require_module(staff, access.modules, access.tenant_id, "calls")
    access.desk.set(ADMIN, access.tenant_id, module="calls", enabled=True, reason=REASON)
    require_module(client, access.modules, access.tenant_id, "calls")
    with pytest.raises(PermissionDeniedError):
        require_module(client, access.modules, access.tenant_id, "outreach")
