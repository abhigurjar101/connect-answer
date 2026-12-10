"""The roles screen: the catalog matches what the code enforces, and who holds what."""

from typing import get_args
from uuid import uuid4

import pytest

from connect.modules.tenants.application.roles import MemberRecord, RoleDirectory
from connect.modules.tenants.application.setup import Actor
from connect.modules.tenants.domain.membership import MembershipRole, SystemRole
from connect.modules.tenants.domain.roles import (
    CAPABILITIES,
    ROLE_DESCRIPTIONS,
    TENANT_ROLES,
    capabilities_of,
)
from connect.modules.tenants.tests.setup_fakes import NOW, SetupWorld
from connect.modules.tenants.tests.test_staff import SUPPORT
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ValidationError
from connect.platform.security.permissions import (
    PERMISSION_LABELS,
    ROLE_LABELS,
    ROLE_PERMISSIONS,
    Permission,
    permissions_of,
)


class MemoryRegister:
    def __init__(self, world: SetupWorld) -> None:
        self._world = world

    def _records(self, role: MembershipRole | None) -> list[MemberRecord]:
        tenant = self._world.tenants.rows[self._world.tenant_id]
        return [
            MemberRecord(
                tenant_id=item.tenant_id.value,
                tenant_name=tenant.name,
                tenant_code=tenant.code,
                user_id=item.user_id,
                role=item.role,
                joined_at=item.created_at,
            )
            for item in self._world.members.rows
            if role is None or item.role == role
        ]

    async def list(
        self, *, role: MembershipRole | None, limit: int, offset: int
    ) -> list[MemberRecord]:
        return self._records(role)[offset : offset + limit]

    async def count(self, *, role: MembershipRole | None) -> int:
        return len(self._records(role))


def test_every_staff_permission_and_role_is_described() -> None:
    assert set(PERMISSION_LABELS) == set(get_args(Permission))
    assert set(ROLE_LABELS) == set(ROLE_PERMISSIONS)
    for granted in ROLE_PERMISSIONS.values():
        assert granted <= set(PERMISSION_LABELS)


def test_every_tenant_role_is_described() -> None:
    assert set(TENANT_ROLES) == set(get_args(SystemRole)) == set(ROLE_DESCRIPTIONS)
    assert len({item.key for item in CAPABILITIES}) == len(CAPABILITIES)


def test_the_tenant_role_table_matches_what_the_use_cases_enforce() -> None:
    """A capability marked administrators-only must be one `require_administrator` refuses
    a member, and the rest must be open to every member."""
    for role in TENANT_ROLES:
        actor = Actor(user_id=uuid4(), is_staff=False, role=role)
        actor.require_member()
        granted = capabilities_of(role)
        try:
            actor.require_administrator()
            is_admin = True
        except PermissionDeniedError:
            is_admin = False
        for item in CAPABILITIES:
            if item.owner_only:
                assert (item.key in granted) == (role == "owner")
            elif item.administrators_only:
                assert (item.key in granted) == is_admin
            else:
                assert item.key in granted
    assert capabilities_of("member") == {"setup.read", "modules.read"}


async def test_staff_see_who_holds_which_role() -> None:
    world = SetupWorld()
    world.join("nurse@example.test", "member")
    world.join("manager@example.test", "admin")
    directory = RoleDirectory(memberships=MemoryRegister(world), people=world.directory)

    page = await directory.members(SUPPORT, role=None, limit=2, offset=0)
    assert page.total == 3
    assert [(item.email, item.record.role) for item in page.items] == [
        ("owner@example.test", "owner"),
        ("nurse@example.test", "member"),
    ]
    assert page.items[0].record.tenant_name == "Example Clinic"
    assert page.items[0].record.joined_at == NOW

    admins = await directory.members(SUPPORT, role="admin", limit=25, offset=0)
    assert [item.email for item in admins.items] == ["manager@example.test"]
    assert admins.total == 1

    with pytest.raises(ValidationError):
        await directory.members(SUPPORT, role="janitor", limit=25, offset=0)


async def test_a_client_cannot_list_people() -> None:
    world = SetupWorld()
    directory = RoleDirectory(memberships=MemoryRegister(world), people=world.directory)
    client = Principal(
        user_id=uuid4(),
        email="owner@example.test",
        kind="client",
        tenant_ids=frozenset({world.tenant_id}),
        roles=frozenset(),
    )
    from connect.modules.tenants.application.staff import StaffActor

    actor = StaffActor(
        user_id=client.user_id,
        email=client.email,
        permissions=frozenset(permissions_of(client)),
    )
    with pytest.raises(PermissionDeniedError):
        await directory.members(actor, role=None, limit=25, offset=0)
