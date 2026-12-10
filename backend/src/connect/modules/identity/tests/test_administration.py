"""Teams, account administration and the organization's sign-in rules, on in-memory ports."""

import builtins
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from connect.modules.identity.application.administration import (
    Account,
    AdminActor,
    AuditEvent,
    OrganizationSignIn,
    PeopleAccounts,
    PersonActivity,
    SignInEvent,
    TeamDirectory,
    Teams,
)
from connect.modules.identity.application.services import LOGIN_FAILED, SignInPolicy
from connect.modules.identity.domain.session import hash_key
from connect.modules.identity.domain.sign_in_settings import (
    SignInSettings,
    check_settings,
    lockout_for,
    session_hours_for,
)
from connect.modules.identity.domain.teams import Team, TeamMember, people_in_view
from connect.modules.identity.tests.fakes import MemoryEvents, MemoryOutbox
from connect.platform.audit import AuditRecord
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.ids import new_id
from connect.platform.messaging.contracts import PASSWORD_RESET_REQUESTED

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")


class MemoryAudit:
    def __init__(self) -> None:
        self.entries: list[AuditRecord] = []

    async def record(self, entry: AuditRecord) -> None:
        self.entries.append(entry)

    @property
    def actions(self) -> list[str]:
        return [entry.action for entry in self.entries]


class MemoryTeams:
    def __init__(self) -> None:
        self.teams: dict[UUID, Team] = {}
        self.rows: list[TeamMember] = []

    async def list(self, tenant_id: UUID) -> builtins.list[Team]:
        return [team for team in self.teams.values() if team.tenant_id == tenant_id]

    async def get(self, tenant_id: UUID, team_id: UUID) -> Team | None:
        team = self.teams.get(team_id)
        return team if team is not None and team.tenant_id == tenant_id else None

    async def add(self, team: Team) -> None:
        if any(item.name.lower() == team.name.lower() for item in self.teams.values()):
            raise ConflictError("another team already has this name")
        self.teams[team.id] = team

    async def save(self, team: Team) -> None:
        self.teams[team.id] = team

    async def members(self, team_ids: Sequence[UUID] | None = None) -> builtins.list[TeamMember]:
        return [row for row in self.rows if team_ids is None or row.team_id in team_ids]

    async def add_member(self, member: TeamMember) -> bool:
        if any(
            row.team_id == member.team_id and row.user_id == member.user_id for row in self.rows
        ):
            return False
        self.rows.append(member)
        return True

    async def remove_member(self, team_id: UUID, user_id: UUID) -> bool:
        before = len(self.rows)
        self.rows = [
            row for row in self.rows if not (row.team_id == team_id and row.user_id == user_id)
        ]
        return len(self.rows) < before


class MemoryAccounts:
    def __init__(self) -> None:
        self.rows: dict[UUID, Account] = {}
        self.ended: list[UUID] = []

    def add(self, name: str, role: str | None = "member", *, verified: bool = True) -> UUID:
        user_id = new_id()
        self.rows[user_id] = Account(
            user_id=user_id,
            email=f"{name.lower()}@example.test",
            full_name=f"{name} Example",
            role=role,
            active=True,
            verified=verified,
            deactivated_at=None,
        )
        return user_id

    async def accounts(self) -> builtins.list[Account]:
        return list(self.rows.values())

    async def get(self, user_id: UUID) -> Account | None:
        return self.rows.get(user_id)

    async def set_active(self, user_id: UUID, active: bool, *, now: datetime) -> None:
        self.rows[user_id] = replace(
            self.rows[user_id], active=active, deactivated_at=None if active else now
        )

    async def end_sessions(self, user_id: UUID, *, now: datetime) -> None:
        self.ended.append(user_id)

    async def two_step(self, user_ids: Sequence[UUID]) -> builtins.set[UUID]:
        return set()

    async def last_signed_in(self, user_ids: Sequence[UUID]) -> dict[UUID, datetime]:
        return {}


class MemorySettings:
    def __init__(self) -> None:
        self.saved: dict[UUID, SignInSettings] = {}

    async def get(self, tenant_id: UUID) -> SignInSettings | None:
        return self.saved.get(tenant_id)

    async def save(
        self, tenant_id: UUID, settings: SignInSettings, *, by: UUID, now: datetime
    ) -> None:
        self.saved[tenant_id] = replace(settings, updated_at=now, updated_by=by)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def _team(name: str, *, manager: UUID | None = None, active: bool = True) -> Team:
    return Team(
        id=new_id(),
        tenant_id=TENANT,
        name=name,
        description="",
        manager_user_id=manager,
        active=active,
        created_at=NOW,
        updated_at=NOW,
    )


def _member(team: Team, user_id: UUID) -> TeamMember:
    return TeamMember(team_id=team.id, user_id=user_id, added_at=NOW, added_by=None)


# ---- domain --------------------------------------------------------------------------------


def test_people_in_view_covers_own_teams_and_managed_teams_only() -> None:
    me, mate, boss, stranger, other_boss = (new_id() for _ in range(5))
    sales = _team("Sales", manager=boss)
    north = _team("North", manager=me)
    closed = _team("Closed", active=False)
    elsewhere = _team("Elsewhere", manager=other_boss)
    members = [
        _member(sales, me),
        _member(sales, mate),
        _member(north, stranger),
        _member(closed, me),
        _member(closed, other_boss),
        _member(elsewhere, new_id()),
    ]
    seen = people_in_view(me, teams=[sales, north, closed, elsewhere], members=members)
    assert seen == {me, mate, boss, stranger}
    # Someone in no team sees only themselves.
    alone = new_id()
    assert people_in_view(alone, teams=[sales], members=members) == {alone}


def test_sign_in_settings_are_checked_and_never_lengthen_the_platform_session() -> None:
    with pytest.raises(ValidationError, match="session lasts"):
        check_settings(require_two_step=False, session_hours=3, lockout_failures=None)
    with pytest.raises(ValidationError, match="locks after"):
        check_settings(require_two_step=False, session_hours=None, lockout_failures=11)
    settings = check_settings(require_two_step=True, session_hours=24, lockout_failures=3)
    assert session_hours_for(settings, 12) == 12
    assert session_hours_for(replace(settings, session_hours=4), 12) == 4
    assert session_hours_for(None, 12) == 12
    assert lockout_for(settings, 5) == 3
    assert lockout_for(SignInSettings(), 5) == 5


# ---- teams ---------------------------------------------------------------------------------


def _teams() -> tuple[Teams, MemoryTeams, MemoryAccounts, MemoryAudit, UUID]:
    store, accounts, audit = MemoryTeams(), MemoryAccounts(), MemoryAudit()
    admin = accounts.add("Avery", "admin")
    return (
        Teams(teams=store, accounts=accounts, audit=audit, clock=Clock()),
        store,
        accounts,
        audit,
        admin,
    )


async def test_administrators_make_teams_with_a_manager_and_members() -> None:
    teams, store, accounts, audit, admin = _teams()
    actor = AdminActor(user_id=admin, is_staff=False, role="admin")
    lead, rep = accounts.add("Lee"), accounts.add("Robin")
    view = await teams.create(actor, TENANT, name="  West   sales ", manager_user_id=lead)
    assert view.team.name == "West sales" and view.team.manager_user_id == lead
    view = await teams.add_member(actor, TENANT, view.team.id, rep)
    # Adding twice is not an error and records nothing more.
    view = await teams.add_member(actor, TENANT, view.team.id, rep)
    assert view.members == (rep,)
    with pytest.raises(ConflictError, match="already has this name"):
        await teams.create(actor, TENANT, name="west SALES")
    other = await teams.create(actor, TENANT, name="Billing")
    await teams.add_member(actor, TENANT, other.team.id, rep)  # a person may be in several
    await teams.remove_member(actor, TENANT, other.team.id, rep)
    assert audit.actions == [
        "team.create",
        "team.member_add",
        "team.create",
        "team.member_add",
        "team.member_remove",
    ]
    member_rows = [entry for entry in audit.entries if entry.action.startswith("team.member")]
    assert all(entry.target_type == "person" for entry in member_rows)
    directory = TeamDirectory(store)
    assert await directory.people_in_view(TENANT, rep) == {rep, lead}
    assert await directory.teams_of(TENANT, lead) == {view.team.id}


async def test_inactive_teams_take_no_members_and_widen_no_view() -> None:
    teams, store, accounts, _, admin = _teams()
    actor = AdminActor(user_id=admin, is_staff=False, role="owner")
    rep, mate = accounts.add("Robin"), accounts.add("Morgan")
    view = await teams.create(actor, TENANT, name="Night shift")
    await teams.add_member(actor, TENANT, view.team.id, rep)
    await teams.add_member(actor, TENANT, view.team.id, mate)
    await teams.set_active(actor, TENANT, view.team.id, False)
    with pytest.raises(ConflictError, match="inactive"):
        await teams.add_member(actor, TENANT, view.team.id, accounts.add("Quinn"))
    directory = TeamDirectory(store)
    assert await directory.people_in_view(TENANT, rep) == {rep}
    assert await directory.active_team(TENANT, view.team.id) is None
    assert await directory.names(TENANT, active_only=True) == {}


async def test_members_and_managers_must_be_active_people_of_the_organization() -> None:
    teams, _, accounts, _, admin = _teams()
    actor = AdminActor(user_id=admin, is_staff=False, role="admin")
    outsider = accounts.add("Casey", role=None)
    gone = accounts.add("Drew")
    await accounts.set_active(gone, False, now=NOW)
    with pytest.raises(ValidationError, match="not one of your people"):
        await teams.create(actor, TENANT, name="Ops", manager_user_id=outsider)
    view = await teams.create(actor, TENANT, name="Ops")
    with pytest.raises(ValidationError, match="deactivated"):
        await teams.add_member(actor, TENANT, view.team.id, gone)
    with pytest.raises(NotFoundError):
        await teams.get(actor, UUID(int=7), view.team.id)


async def test_only_administrators_manage_teams() -> None:
    teams, _, accounts, _, _ = _teams()
    member = AdminActor(user_id=accounts.add("Robin"), is_staff=False, role="member")
    custom = AdminActor(user_id=new_id(), is_staff=False, role="custom_0123456789")
    for actor in (member, custom):
        with pytest.raises(PermissionDeniedError):
            await teams.create(actor, TENANT, name="Mine")
    staff = AdminActor(user_id=new_id(), is_staff=True, role=None)
    assert (await teams.create(staff, TENANT, name="Made by staff")).team.active


# ---- accounts ------------------------------------------------------------------------------


def _accounts() -> tuple[
    PeopleAccounts, MemoryAccounts, MemoryEvents, MemoryOutbox, MemoryAudit, MemorySettings, Clock
]:
    accounts, events, outbox, audit = (
        MemoryAccounts(),
        MemoryEvents(),
        MemoryOutbox(),
        MemoryAudit(),
    )
    settings, clock = MemorySettings(), Clock()
    service = PeopleAccounts(
        accounts=accounts,
        events=events,
        settings=settings,
        outbox=outbox,
        audit=audit,
        policy=SignInPolicy(),
        clock=clock,
    )
    return service, accounts, events, outbox, audit, settings, clock


async def test_deactivating_ends_sessions_and_reactivating_gives_access_back() -> None:
    service, accounts, _, _, audit, _, _ = _accounts()
    admin = accounts.add("Avery", "admin")
    actor = AdminActor(user_id=admin, is_staff=False, role="admin")
    rep = accounts.add("Robin")
    view = await service.deactivate(actor, TENANT, rep)
    assert view.status == "deactivated" and accounts.ended == [rep]
    with pytest.raises(ConflictError, match="already deactivated"):
        await service.deactivate(actor, TENANT, rep)
    with pytest.raises(ConflictError, match="reactivate this account"):
        await service.send_reset_link(actor, TENANT, rep, organization_code="demo")
    view = await service.reactivate(actor, TENANT, rep)
    assert view.status == "active" and view.account.role == "member"
    assert audit.actions == ["people.deactivate", "people.reactivate"]


async def test_nobody_deactivates_themselves_or_the_owner() -> None:
    service, accounts, _, _, _, _, _ = _accounts()
    owner = accounts.add("Olive", "owner")
    admin = accounts.add("Avery", "admin")
    actor = AdminActor(user_id=admin, is_staff=False, role="admin")
    with pytest.raises(PermissionDeniedError, match="own account"):
        await service.deactivate(actor, TENANT, admin)
    with pytest.raises(PermissionDeniedError, match="owner"):
        await service.deactivate(actor, TENANT, owner)
    with pytest.raises(PermissionDeniedError):
        await service.deactivate(
            AdminActor(user_id=new_id(), is_staff=False, role="member"), TENANT, admin
        )
    with pytest.raises(NotFoundError):
        await service.deactivate(actor, TENANT, accounts.add("Former", role=None))


async def test_a_reset_link_is_queued_for_the_worker_and_never_shows_a_password() -> None:
    service, accounts, _, outbox, audit, _, _ = _accounts()
    actor = AdminActor(user_id=accounts.add("Avery", "admin"), is_staff=False, role="admin")
    rep = accounts.add("Robin")
    await service.send_reset_link(actor, TENANT, rep, organization_code="demo")
    assert outbox.events == [
        (TENANT, PASSWORD_RESET_REQUESTED.type, {"user_id": str(rep), "organization": "demo"})
    ]
    assert audit.entries[-1].detail in ({}, None)
    with pytest.raises(ConflictError, match="confirmed"):
        await service.send_reset_link(
            actor, TENANT, accounts.add("Newbie", verified=False), organization_code="demo"
        )


async def test_wrong_passwords_lock_by_the_organizations_count_and_unlock_lifts_it() -> None:
    service, accounts, events, _, audit, settings, clock = _accounts()
    actor = AdminActor(user_id=accounts.add("Avery", "admin"), is_staff=False, role="admin")
    rep = accounts.add("Robin")
    subject = hash_key("robin@example.test")
    settings.saved[TENANT] = SignInSettings(lockout_failures=3)
    for minute in range(3):
        await events.record(
            event_type=LOGIN_FAILED,
            user_id=None,
            subject_hash=subject,
            client_hash="",
            occurred_at=NOW - timedelta(minutes=minute + 1),
        )
    assert (await service.get(actor, TENANT, rep)).locked
    view = await service.unlock(actor, TENANT, rep)
    assert not view.locked
    assert audit.actions == ["people.unlock"]
    # Later wrong passwords count again from the unlock.
    clock.now = NOW + timedelta(minutes=1)
    for _ in range(2):
        await events.record(
            event_type=LOGIN_FAILED,
            user_id=None,
            subject_hash=subject,
            client_hash="",
            occurred_at=clock.now,
        )
    assert not (await service.get(actor, TENANT, rep)).locked


# ---- activity and settings -----------------------------------------------------------------


class MemoryActivity:
    def __init__(self, sign_ins: list[SignInEvent], changes: list[AuditEvent]) -> None:
        self._sign_ins = sign_ins
        self._changes = changes

    async def sign_ins(self, user_id: UUID, *, limit: int) -> builtins.list[SignInEvent]:
        return self._sign_ins[:limit]

    async def changes(self, user_id: UUID, *, limit: int) -> builtins.list[AuditEvent]:
        return self._changes[:limit]


async def test_activity_merges_sign_ins_and_changes_newest_first_with_labels() -> None:
    accounts = MemoryAccounts()
    admin = accounts.add("Avery", "admin")
    rep = accounts.add("Robin")
    source = MemoryActivity(
        [
            SignInEvent(at=NOW - timedelta(hours=2), event_type="login_succeeded"),
            SignInEvent(at=NOW - timedelta(hours=3), event_type="login_failed"),
        ],
        [
            AuditEvent(
                at=NOW - timedelta(hours=1),
                action="people.deactivate",
                actor_kind="user",
                actor_id=admin,
                target_type="person",
                target_id=str(rep),
            )
        ],
    )
    entries = await PersonActivity(accounts=accounts, source=source).activity(
        AdminActor(user_id=admin, is_staff=False, role="admin"), TENANT, rep
    )
    assert [item.label for item in entries] == [
        "Account deactivated",
        "Signed in with a password",
        "Wrong password",
    ]
    assert entries[0].by_user_id == admin and entries[1].by_user_id is None


async def test_saving_sign_in_rules_records_only_what_changed() -> None:
    settings, audit = MemorySettings(), MemoryAudit()
    service = OrganizationSignIn(settings=settings, audit=audit, clock=Clock())
    actor = AdminActor(user_id=new_id(), is_staff=False, role="owner")
    assert await service.get(actor, TENANT) == SignInSettings()
    saved = await service.save(
        actor, TENANT, require_two_step=True, session_hours=8, lockout_failures=None
    )
    assert saved.require_two_step and saved.session_hours == 8
    assert audit.entries[-1].detail == {"require_two_step": True, "session_hours": 8}
    await service.save(actor, TENANT, require_two_step=True, session_hours=8, lockout_failures=None)
    assert len(audit.entries) == 1
    with pytest.raises(PermissionDeniedError):
        await service.save(
            AdminActor(user_id=new_id(), is_staff=False, role="member"),
            TENANT,
            require_two_step=False,
            session_hours=None,
            lockout_failures=None,
        )
