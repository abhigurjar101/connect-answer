"""Tenant domain and use case tests."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from connect.modules.tenants.application.commands import AddMembershipCommand, CreateTenantCommand
from connect.modules.tenants.application.services import AddMembership, CreateTenant, ListTenants
from connect.modules.tenants.domain.tenant import validate_name, validate_slug
from connect.modules.tenants.tests.fakes import MemoryMemberships, MemoryOutbox, MemoryTenants
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError


def test_slug_and_name_rules() -> None:
    assert validate_slug("Example-Medical") == "example-medical"
    assert validate_name("  Northwind  ") == "Northwind"
    with pytest.raises(ValidationError):
        validate_slug("has space")
    with pytest.raises(ValidationError):
        validate_name("  ")


async def test_create_tenant_writes_an_outbox_event() -> None:
    tenants = MemoryTenants()
    outbox = MemoryOutbox()
    moment = datetime(2026, 11, 12, tzinfo=UTC)
    created = await CreateTenant(tenants, outbox, clock=lambda: moment).execute(
        CreateTenantCommand(name="Example Medical", slug="example-medical", healthcare_enabled=True)
    )
    assert created.slug == "example-medical"
    assert created.healthcare_enabled is True
    assert outbox.events[0][1] == "tenant.created"
    assert outbox.events[0][2]["slug"] == "example-medical"


async def test_duplicate_slug_conflicts() -> None:
    tenants = MemoryTenants()
    service = CreateTenant(
        tenants, MemoryOutbox(), clock=lambda: datetime(2026, 11, 12, tzinfo=UTC)
    )
    command = CreateTenantCommand(name="Example", slug="example", healthcare_enabled=False)
    await service.execute(command)
    with pytest.raises(ConflictError):
        await service.execute(command)


async def test_list_tenants_returns_a_cursor() -> None:
    tenants = MemoryTenants()
    outbox = MemoryOutbox()
    start = datetime(2026, 11, 12, tzinfo=UTC)
    times = iter(start + timedelta(minutes=index) for index in range(3))
    service = CreateTenant(tenants, outbox, clock=lambda: next(times))
    created = [
        await service.execute(
            CreateTenantCommand(
                name=f"Tenant {index}", slug=f"tenant-{index}", healthcare_enabled=False
            )
        )
        for index in range(3)
    ]
    first = await ListTenants(tenants).execute(tenant_ids=None, limit=2, cursor=None)
    assert [item.slug for item in first.items] == ["tenant-0", "tenant-1"]
    assert first.next_cursor == str(created[1].id.value)
    second = await ListTenants(tenants).execute(
        tenant_ids=None,
        limit=2,
        cursor=UUID(first.next_cursor or ""),
    )
    assert [item.slug for item in second.items] == ["tenant-2"]
    assert second.next_cursor is None


async def test_add_membership_requires_a_tenant() -> None:
    service = AddMembership(MemoryTenants(), MemoryMemberships(), MemoryOutbox())
    with pytest.raises(NotFoundError):
        await service.execute(
            AddMembershipCommand(
                tenant_id=UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
                user_id=UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
                role="owner",
            )
        )
