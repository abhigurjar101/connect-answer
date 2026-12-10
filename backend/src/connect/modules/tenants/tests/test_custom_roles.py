"""An organization's own roles, and inviting people with them, on in-memory ports."""

import builtins
from collections.abc import Mapping

import pytest

from connect.modules.tenants.application.custom_roles import BUILT_IN, OWNER_FULL, Roles
from connect.modules.tenants.application.people import People
from connect.modules.tenants.domain.custom_roles import (
    FIXED_FOR_CUSTOM,
    SYSTEM_ROLE_NAMES,
    RoleRecord,
)
from connect.modules.tenants.domain.membership import is_custom_role, parse_role
from connect.modules.tenants.tests.setup_fakes import NOW, SetupWorld
from connect.platform.common.errors import ConflictError, PermissionDeniedError, ValidationError
from connect.platform.security.catalog import (
    CRM_ALL_ACCOUNTS,
    ORGANIZATION_PEOPLE,
    ROLE_DEFAULTS,
    WORKQUEUE_SEE,
    Level,
)


class MemoryRoles:
    def __init__(self, world: SetupWorld) -> None:
        self.world = world
        self.records: dict[str, RoleRecord] = {
            code: RoleRecord(
                code=code, name=name, description="", is_system=True, based_on=None, updated_at=None
            )
            for code, name in SYSTEM_ROLE_NAMES.items()
        }
        self.grants: dict[str, dict[str, Level]] = {
            code: dict(levels) for code, levels in ROLE_DEFAULTS.items()
        }

    async def list(self) -> builtins.list[RoleRecord]:
        return list(self.records.values())

    async def get(self, code: str) -> RoleRecord | None:
        return self.records.get(code)

    def _clash(self, record: RoleRecord) -> None:
        for other in self.records.values():
            if other.code != record.code and other.name.lower() == record.name.lower():
                raise ConflictError("another role already has this name")

    async def add(self, record: RoleRecord) -> None:
        self._clash(record)
        self.records[record.code] = record

    async def save(self, record: RoleRecord) -> None:
        self._clash(record)
        self.records[record.code] = record

    async def delete(self, code: str) -> None:
        del self.records[code]
        self.grants.pop(code, None)

    async def levels(self, code: str) -> Mapping[str, Level]:
        return dict(self.grants.get(code, {}))

    async def set_level(self, code: str, functionality: str, level: Level) -> None:
        self.grants.setdefault(code, {})[functionality] = level

    async def holders(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in self.world.members.rows:
            counts[row.role] = counts.get(row.role, 0) + 1
        return counts

    async def invited(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in self.world.invitations.rows.values():
            if row.is_open:
                counts[row.role] = counts.get(row.role, 0) + 1
        return counts

    async def names(self) -> dict[str, str]:
        return {code: record.name for code, record in self.records.items() if not record.is_system}


def _people(world: SetupWorld, roles: MemoryRoles) -> People:
    return People(
        members=world.members,
        invitations=world.invitations,
        directory=world.directory,
        outbox=world.outbox,
        audit=world.audit,
        roles=roles,
        clock=lambda: NOW,
    )


def test_custom_role_codes_are_told_apart_from_built_in_ones() -> None:
    assert is_custom_role("custom_0123456789")
    assert not is_custom_role("custom_XYZ")
    assert parse_role("custom_abcdef0123") == "custom_abcdef0123"
    with pytest.raises(ValidationError):
        parse_role("superuser")


async def test_copying_a_role_keeps_its_levels_but_never_people_management() -> None:
    world = SetupWorld()
    roles_store = MemoryRoles(world)
    roles = Roles(roles=roles_store, audit=world.audit, clock=lambda: NOW)
    actor = await world.actor()
    access = await roles.copy(actor, from_role="admin", name="Office lead")
    code = access.summary.record.code
    assert is_custom_role(code) and access.locked == ""
    assert access.summary.record.based_on == "admin"
    levels = await roles_store.levels(code)
    assert levels[ORGANIZATION_PEOPLE] is Level.DENY
    assert levels[CRM_ALL_ACCOUNTS] is ROLE_DEFAULTS["admin"][CRM_ALL_ACCOUNTS]
    fixed = {
        item.code: item.fixed
        for feature in access.features
        for item in feature.functionalities
        if item.fixed
    }
    assert fixed == FIXED_FOR_CUSTOM
    with pytest.raises(ValidationError, match="owners and administrators"):
        await roles.set_level(actor, code, ORGANIZATION_PEOPLE, Level.READ)
    await roles.set_level(actor, code, WORKQUEUE_SEE, Level.DENY)
    assert (await roles_store.levels(code))[WORKQUEUE_SEE] is Level.DENY
    with pytest.raises(ConflictError, match="already has this name"):
        await roles.copy(actor, from_role="member", name="office LEAD")
    assert world.audit.actions == ["role.create", "role.permission_set"]


async def test_built_in_roles_are_read_only() -> None:
    world = SetupWorld()
    roles = Roles(roles=MemoryRoles(world), audit=world.audit, clock=lambda: NOW)
    actor = await world.actor()
    assert (await roles.view(actor, "owner")).locked == OWNER_FULL
    assert (await roles.view(actor, "member")).locked == BUILT_IN
    with pytest.raises(ConflictError, match="Built-in"):
        await roles.set_level(actor, "member", WORKQUEUE_SEE, Level.DENY)
    with pytest.raises(ConflictError, match="Built-in"):
        await roles.delete(actor, "admin")
    with pytest.raises(ValidationError):
        await roles.copy(actor, from_role="member", name="Owner")
    member = await world.actor(world.join("member@example.test", "member"))
    with pytest.raises(PermissionDeniedError):
        await roles.list(member)


async def test_a_role_is_deleted_only_when_nobody_holds_it_or_is_invited_with_it() -> None:
    world = SetupWorld()
    roles_store = MemoryRoles(world)
    roles = Roles(roles=roles_store, audit=world.audit, clock=lambda: NOW)
    people = _people(world, roles_store)
    actor = await world.actor()
    code = (await roles.copy(actor, from_role="member", name="Driver")).summary.record.code
    invitation = await people.invite(actor, world.tenant_id, email="new@example.test", role=code)
    with pytest.raises(ConflictError, match="open invitation"):
        await roles.delete(actor, code)
    await people.revoke(actor, world.tenant_id, invitation.id)
    holder = world.join("driver@example.test", "member")
    await people.change_role(actor, world.tenant_id, holder, code)
    with pytest.raises(ConflictError, match="1 person holds"):
        await roles.delete(actor, code)
    await people.change_role(actor, world.tenant_id, holder, "member")
    await roles.delete(actor, code)
    assert code not in roles_store.records
    # Once gone it cannot be given.
    with pytest.raises(ValidationError, match="not in your organization"):
        await people.change_role(actor, world.tenant_id, holder, code)


async def test_members_show_the_role_name_people_read() -> None:
    world = SetupWorld()
    roles_store = MemoryRoles(world)
    roles = Roles(roles=roles_store, audit=world.audit, clock=lambda: NOW)
    people = _people(world, roles_store)
    actor = await world.actor()
    code = (await roles.copy(actor, from_role="member", name="Driver")).summary.record.code
    holder = world.join("driver@example.test", "member")
    await people.change_role(actor, world.tenant_id, holder, code)
    labels = {
        item.user_id: item.role_label for item in await people.members(actor, world.tenant_id)
    }
    assert labels[holder] == "Driver"
    assert labels[world.owner_id] == "Owner"


async def test_a_spreadsheet_invites_each_row_and_reports_the_rest() -> None:
    world = SetupWorld()
    roles_store = MemoryRoles(world)
    people = _people(world, roles_store)
    actor = await world.actor()
    world.join("already@example.test", "member")
    results = await people.invite_many(
        actor,
        world.tenant_id,
        [
            ("one@example.test", "member"),
            ("ONE@example.test", "admin"),
            ("two@example.test", ""),
            ("already@example.test", "member"),
            ("not an address", "member"),
            ("three@example.test", "owner"),
            ("four@example.test", "custom_0000000000"),
        ],
    )
    assert [(item.email, item.outcome) for item in results] == [
        ("one@example.test", "invited"),
        ("ONE@example.test", "skipped"),
        ("two@example.test", "invited"),
        ("already@example.test", "skipped"),
        ("not an address", "failed"),
        ("three@example.test", "failed"),
        ("four@example.test", "failed"),
    ]
    open_roles = sorted(item.role for item in world.invitations.rows.values())
    assert open_roles == ["member", "member"]
    with pytest.raises(ValidationError, match="at most"):
        await people.invite_many(actor, world.tenant_id, [("x@example.test", "member")] * 201)
    member = await world.actor(world.join("m@example.test", "member"))
    with pytest.raises(PermissionDeniedError):
        await people.invite_many(member, world.tenant_id, [("x@example.test", "member")])
