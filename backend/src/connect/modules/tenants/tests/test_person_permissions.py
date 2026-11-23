"""One person's permissions: what their role gives, what is set on them, and who may change
them."""

from collections.abc import Mapping
from uuid import UUID

import pytest

from connect.modules.tenants.application.permissions import (
    OWNER,
    ROLE_DENIES,
    YOURSELF,
    FunctionalityAccess,
    PersonAccess,
    PersonPermissions,
)
from connect.modules.tenants.tests.setup_fakes import SetupWorld
from connect.platform.common.errors import NotFoundError, PermissionDeniedError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.security.catalog import (
    ORGANIZATION_PEOPLE,
    ROLE_DEFAULTS,
    SALES_AGENT_LEADS,
    SALES_AGENT_SETTINGS,
    Level,
)


class MemoryPermissions:
    def __init__(self) -> None:
        self.roles: dict[str, dict[str, Level]] = {
            role: dict(levels) for role, levels in ROLE_DEFAULTS.items()
        }
        self.people: dict[UUID, dict[str, Level]] = {}
        self.granted_by: dict[tuple[UUID, str], UUID] = {}

    async def role_levels(self, role: str) -> Mapping[str, Level]:
        return self.roles.get(role, {})

    async def person_levels(self, user_id: UUID) -> Mapping[str, Level]:
        return self.people.get(user_id, {})

    async def set_person_level(
        self, user_id: UUID, code: str, level: Level, *, granted_by: UUID
    ) -> None:
        self.people.setdefault(user_id, {})[code] = level
        self.granted_by[(user_id, code)] = granted_by

    async def clear_person_level(self, user_id: UUID, code: str) -> None:
        self.people.get(user_id, {}).pop(code, None)


def _desk(world: SetupWorld) -> tuple[PersonPermissions, MemoryPermissions]:
    store = MemoryPermissions()
    return PersonPermissions(members=world.members, permissions=store, audit=world.audit), store


def _item(access: PersonAccess, code: str) -> FunctionalityAccess:
    for feature in access.features:
        for item in feature.functionalities:
            if item.code == code:
                return item
    raise AssertionError(code)


async def test_a_member_starts_with_what_their_role_gives() -> None:
    world = SetupWorld()
    member = world.join("pat@example.com", "member")
    desk, _ = _desk(world)
    access = await desk.view(await world.actor(), world.tenant_id, member)
    assert access.locked == ""
    leads = _item(access, SALES_AGENT_LEADS)
    assert leads.from_role is Level.WRITE
    assert leads.on_person is None
    assert leads.effective is Level.WRITE


async def test_raising_and_denying_one_person_and_going_back_to_the_role() -> None:
    world = SetupWorld()
    member = world.join("pat@example.com", "member")
    desk, store = _desk(world)
    owner = await world.actor()
    raised = await desk.set(owner, world.tenant_id, member, SALES_AGENT_SETTINGS, Level.WRITE)
    assert _item(raised, SALES_AGENT_SETTINGS).effective is Level.WRITE
    assert store.granted_by[(member, SALES_AGENT_SETTINGS)] == world.owner_id
    denied = await desk.set(owner, world.tenant_id, member, SALES_AGENT_LEADS, Level.DENY)
    assert _item(denied, SALES_AGENT_LEADS).effective is Level.DENY
    back = await desk.set(owner, world.tenant_id, member, SALES_AGENT_LEADS, None)
    leads = _item(back, SALES_AGENT_LEADS)
    assert leads.on_person is None and leads.effective is Level.WRITE
    # Every change is in the audit log: who, whom, what, before and after.
    assert world.audit.actions == ["permissions.set", "permissions.set", "permissions.clear"]
    last = world.audit.entries[-1]
    assert (last.actor_kind, last.actor_id) == ("user", world.owner_id)
    assert (last.target_type, last.target_id) == ("person", str(member))
    assert last.detail == {"functionality": SALES_AGENT_LEADS, "before": "deny", "after": "role"}


async def test_an_allow_where_the_role_denies_is_refused() -> None:
    world = SetupWorld()
    member = world.join("pat@example.com", "member")
    desk, store = _desk(world)
    owner = await world.actor()
    with pytest.raises(ValidationError, match="deny always wins"):
        await desk.set(owner, world.tenant_id, member, ORGANIZATION_PEOPLE, Level.READ)
    assert store.people == {}
    # A deny on top of the role's deny changes nothing, and is allowed.
    await desk.set(owner, world.tenant_id, member, ORGANIZATION_PEOPLE, Level.DENY)
    assert ROLE_DENIES.startswith("Their role denies this")


async def test_nobody_changes_their_own_permissions_or_the_owners() -> None:
    world = SetupWorld()
    admin = world.join("ali@example.com", "admin")
    desk, _ = _desk(world)
    as_admin = await world.actor(admin)
    with pytest.raises(PermissionDeniedError, match=YOURSELF):
        await desk.set(as_admin, world.tenant_id, admin, SALES_AGENT_LEADS, Level.DENY)
    with pytest.raises(PermissionDeniedError, match=OWNER):
        await desk.set(as_admin, world.tenant_id, world.owner_id, SALES_AGENT_LEADS, Level.DENY)
    assert (await desk.view(as_admin, world.tenant_id, admin)).locked == YOURSELF
    assert (await desk.view(as_admin, world.tenant_id, world.owner_id)).locked == OWNER


async def test_members_cannot_see_or_change_permissions() -> None:
    world = SetupWorld()
    member = world.join("pat@example.com", "member")
    other = world.join("sam@example.com", "member")
    desk, _ = _desk(world)
    as_member = await world.actor(member)
    with pytest.raises(PermissionDeniedError):
        await desk.view(as_member, world.tenant_id, other)
    with pytest.raises(PermissionDeniedError):
        await desk.set(as_member, world.tenant_id, other, SALES_AGENT_LEADS, Level.DENY)


async def test_unknown_people_and_permissions_are_refused() -> None:
    world = SetupWorld()
    member = world.join("pat@example.com", "member")
    desk, _ = _desk(world)
    owner = await world.actor()
    with pytest.raises(NotFoundError):
        await desk.view(owner, world.tenant_id, new_id())
    with pytest.raises(ValidationError, match="does not exist"):
        await desk.set(owner, world.tenant_id, member, "organization.nothing", Level.READ)


async def test_someone_in_another_organization_is_not_found() -> None:
    world = SetupWorld()
    elsewhere = world.join("kim@example.com", "member", tenant_id=new_id())
    desk, _ = _desk(world)
    with pytest.raises(NotFoundError):
        await desk.view(await world.actor(), world.tenant_id, elsewhere)
