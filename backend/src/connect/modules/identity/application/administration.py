"""An administrator's work on the organization's people: teams and their managers,
deactivating and reactivating an account, sending a reset link, lifting a lock, a person's
activity, and the organization's sign-in settings.

Everything here is for the organization's owner and administrators (and staff, who look
after an organization); the route's permission check (`organization.people`) comes first.
Nobody deactivates themselves or the owner, so an organization always keeps someone who
can undo a mistake. Every change goes into the organization's audit log with ids and short
labels only.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from connect.modules.identity.application.mfa import MFA_FAILED
from connect.modules.identity.application.ports import AuthEventLog
from connect.modules.identity.application.services import (
    ACCOUNT_UNLOCKED,
    LOGIN_FAILED,
    PASSWORD_RESET,
    SignInPolicy,
)
from connect.modules.identity.domain.session import hash_key
from connect.modules.identity.domain.sign_in_settings import (
    SignInSettings,
    check_settings,
    lockout_for,
)
from connect.modules.identity.domain.teams import (
    MAX_MEMBERS,
    MAX_TEAMS,
    Team,
    TeamMember,
    clean_team_description,
    clean_team_name,
    people_in_view,
)
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.messaging.contracts import PASSWORD_RESET_REQUESTED
from connect.platform.messaging.ports import OutboxWriter

_ADMINISTRATORS = frozenset({"owner", "admin"})

AccountStatus = Literal["active", "deactivated"]


@dataclass(frozen=True, slots=True)
class AdminActor:
    """Who is asking. `role` is their role in this organization, or None for staff."""

    user_id: UUID
    is_staff: bool
    role: str | None

    def require_administrator(self) -> None:
        if self.is_staff:
            return
        if self.role not in _ADMINISTRATORS:
            raise PermissionDeniedError("only an owner or administrator can do this")

    @property
    def audit_kind(self) -> Literal["user", "staff"]:
        return "staff" if self.is_staff else "user"


@dataclass(frozen=True, slots=True)
class Account:
    user_id: UUID
    email: str
    full_name: str
    # None when the person holds no role here (their membership was removed).
    role: str | None
    active: bool
    verified: bool
    deactivated_at: datetime | None
    # When the account was made (the old Users list's "Created On"). None in older fakes.
    created_at: datetime | None = None


# ---- ports -----------------------------------------------------------------------------


class TeamStore(Protocol):
    async def list(self, tenant_id: UUID) -> builtins.list[Team]: ...

    async def get(self, tenant_id: UUID, team_id: UUID) -> Team | None: ...

    async def add(self, team: Team) -> None:
        """Raises `ConflictError` when another team has the name."""
        ...

    async def save(self, team: Team) -> None:
        """Raises `ConflictError` when another team has the name."""
        ...

    async def members(self, team_ids: Sequence[UUID] | None = None) -> builtins.list[TeamMember]:
        """The members of these teams, or of every team."""
        ...

    async def add_member(self, member: TeamMember) -> bool:
        """False when the person was already in the team."""
        ...

    async def remove_member(self, team_id: UUID, user_id: UUID) -> bool: ...


class AccountStore(Protocol):
    async def accounts(self) -> builtins.list[Account]:
        """Every account of the organization, with its role."""
        ...

    async def get(self, user_id: UUID) -> Account | None: ...

    async def set_active(self, user_id: UUID, active: bool, *, now: datetime) -> None: ...

    async def end_sessions(self, user_id: UUID, *, now: datetime) -> None: ...

    async def two_step(self, user_ids: Sequence[UUID]) -> builtins.set[UUID]:
        """The people who have an authenticator app or a passkey."""
        ...

    async def last_signed_in(self, user_ids: Sequence[UUID]) -> dict[UUID, datetime]: ...


class SignInSettingsStore(Protocol):
    async def get(self, tenant_id: UUID) -> SignInSettings | None: ...

    async def save(
        self, tenant_id: UUID, settings: SignInSettings, *, by: UUID, now: datetime
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class SignInEvent:
    at: datetime
    event_type: str


@dataclass(frozen=True, slots=True)
class AuditEvent:
    at: datetime
    action: str
    actor_id: UUID | None
    actor_kind: str
    target_type: str
    target_id: str


class ActivitySource(Protocol):
    async def sign_ins(self, user_id: UUID, *, limit: int) -> builtins.list[SignInEvent]:
        """The person's sign-in events, newest first."""
        ...

    async def changes(self, user_id: UUID, *, limit: int) -> builtins.list[AuditEvent]:
        """Audit entries the person made or that were about them, newest first."""
        ...


# ---- teams -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TeamView:
    team: Team
    members: tuple[UUID, ...]


class Teams:
    def __init__(
        self,
        *,
        teams: TeamStore,
        accounts: AccountStore,
        audit: AuditLog,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._teams = teams
        self._accounts = accounts
        self._audit = audit
        self._clock = clock or utcnow

    async def _record(self, actor: AdminActor, action: str, team_id: UUID, **detail: str) -> None:
        await self._audit.record(
            AuditRecord(
                actor_kind=actor.audit_kind,
                actor_id=actor.user_id,
                action=action,
                target_type="team",
                target_id=str(team_id),
                detail=detail,
            )
        )

    async def _record_person(
        self, actor: AdminActor, action: str, user_id: UUID, **detail: str
    ) -> None:
        """A change to someone's team places is about them: it shows on their activity."""
        await self._audit.record(
            AuditRecord(
                actor_kind=actor.audit_kind,
                actor_id=actor.user_id,
                action=action,
                target_type="person",
                target_id=str(user_id),
                detail=detail,
            )
        )

    async def list(self, actor: AdminActor, tenant_id: UUID) -> builtins.list[TeamView]:
        actor.require_administrator()
        teams = await self._teams.list(tenant_id)
        members = await self._teams.members([team.id for team in teams])
        by_team: dict[UUID, builtins.list[UUID]] = {}
        for member in members:
            by_team.setdefault(member.team_id, []).append(member.user_id)
        ordered = sorted(teams, key=lambda team: (not team.active, team.name.lower()))
        return [TeamView(team=team, members=tuple(by_team.get(team.id, ()))) for team in ordered]

    async def get(self, actor: AdminActor, tenant_id: UUID, team_id: UUID) -> TeamView:
        actor.require_administrator()
        team = await self._existing(tenant_id, team_id)
        members = await self._teams.members([team.id])
        return TeamView(team=team, members=tuple(item.user_id for item in members))

    async def _existing(self, tenant_id: UUID, team_id: UUID) -> Team:
        team = await self._teams.get(tenant_id, team_id)
        if team is None or team.tenant_id != tenant_id:
            raise NotFoundError("that team is not in your organization")
        return team

    async def _person(self, user_id: UUID, *, what: str) -> Account:
        account = await self._accounts.get(user_id)
        if account is None or account.role is None:
            raise ValidationError(f"the {what} is not one of your people")
        if not account.active:
            raise ValidationError(f"the {what} is deactivated. Reactivate them first")
        return account

    async def create(
        self,
        actor: AdminActor,
        tenant_id: UUID,
        *,
        name: str,
        description: str = "",
        manager_user_id: UUID | None = None,
    ) -> TeamView:
        actor.require_administrator()
        cleaned = clean_team_name(name)
        about = clean_team_description(description)
        if len(await self._teams.list(tenant_id)) >= MAX_TEAMS:
            raise ConflictError(f"an organization has at most {MAX_TEAMS} teams")
        if manager_user_id is not None:
            await self._person(manager_user_id, what="manager")
        now = self._clock()
        team = Team(
            id=new_id(),
            tenant_id=tenant_id,
            name=cleaned,
            description=about,
            manager_user_id=manager_user_id,
            active=True,
            created_at=now,
            updated_at=now,
        )
        await self._teams.add(team)
        await self._record(actor, "team.create", team.id)
        return TeamView(team=team, members=())

    async def change(
        self,
        actor: AdminActor,
        tenant_id: UUID,
        team_id: UUID,
        *,
        name: str,
        description: str,
        manager_user_id: UUID | None,
    ) -> TeamView:
        """Rename the team, describe it, or change or clear its manager."""
        actor.require_administrator()
        team = await self._existing(tenant_id, team_id)
        if manager_user_id is not None and manager_user_id != team.manager_user_id:
            await self._person(manager_user_id, what="manager")
        changed = replace(
            team,
            name=clean_team_name(name),
            description=clean_team_description(description),
            manager_user_id=manager_user_id,
            updated_at=self._clock(),
        )
        if changed != replace(team, updated_at=changed.updated_at):
            await self._teams.save(changed)
            detail: dict[str, str] = {}
            if changed.name != team.name:
                detail["renamed"] = "yes"
            if changed.manager_user_id != team.manager_user_id:
                detail["manager"] = str(changed.manager_user_id or "none")
            await self._record(actor, "team.change", team.id, **detail)
        return await self.get(actor, tenant_id, team_id)

    async def set_active(
        self, actor: AdminActor, tenant_id: UUID, team_id: UUID, active: bool
    ) -> TeamView:
        """An inactive team keeps its members but widens nobody's view and takes no work."""
        actor.require_administrator()
        team = await self._existing(tenant_id, team_id)
        if team.active != active:
            await self._teams.save(replace(team, active=active, updated_at=self._clock()))
            await self._record(actor, "team.reactivate" if active else "team.deactivate", team.id)
        return await self.get(actor, tenant_id, team_id)

    async def add_member(
        self, actor: AdminActor, tenant_id: UUID, team_id: UUID, user_id: UUID
    ) -> TeamView:
        actor.require_administrator()
        team = await self._existing(tenant_id, team_id)
        if not team.active:
            raise ConflictError("this team is inactive. Reactivate it first")
        await self._person(user_id, what="person")
        if len(await self._teams.members([team.id])) >= MAX_MEMBERS:
            raise ConflictError(f"a team has at most {MAX_MEMBERS} people")
        added = await self._teams.add_member(
            TeamMember(
                team_id=team.id, user_id=user_id, added_at=self._clock(), added_by=actor.user_id
            )
        )
        if added:
            await self._record_person(actor, "team.member_add", user_id, team=str(team.id))
        return await self.get(actor, tenant_id, team_id)

    async def remove_member(
        self, actor: AdminActor, tenant_id: UUID, team_id: UUID, user_id: UUID
    ) -> TeamView:
        actor.require_administrator()
        team = await self._existing(tenant_id, team_id)
        if await self._teams.remove_member(team.id, user_id):
            await self._record_person(actor, "team.member_remove", user_id, team=str(team.id))
        return await self.get(actor, tenant_id, team_id)


class TeamDirectory:
    """What other modules ask about teams (through the host): whose work a person sees,
    which teams a person is in, and whether a team can take work. No actor: the caller's
    own permission check has been made."""

    def __init__(self, teams: TeamStore) -> None:
        self._teams = teams

    async def people_in_view(self, tenant_id: UUID, user_id: UUID) -> frozenset[UUID]:
        teams = await self._teams.list(tenant_id)
        members = await self._teams.members([team.id for team in teams if team.active])
        return people_in_view(user_id, teams=teams, members=members)

    async def teams_of(self, tenant_id: UUID, user_id: UUID) -> frozenset[UUID]:
        """The active teams the person is in or manages."""
        teams = {team.id: team for team in await self._teams.list(tenant_id) if team.active}
        members = await self._teams.members(list(teams))
        found = {item.team_id for item in members if item.user_id == user_id}
        found |= {team.id for team in teams.values() if team.manager_user_id == user_id}
        return frozenset(found)

    async def active_team(self, tenant_id: UUID, team_id: UUID) -> Team | None:
        team = await self._teams.get(tenant_id, team_id)
        if team is None or team.tenant_id != tenant_id or not team.active:
            return None
        return team

    async def names(self, tenant_id: UUID, *, active_only: bool = False) -> dict[UUID, str]:
        return {
            team.id: team.name
            for team in await self._teams.list(tenant_id)
            if team.active or not active_only
        }


# ---- accounts ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AccountView:
    account: Account
    status: AccountStatus
    locked: bool
    two_step: bool
    last_signed_in_at: datetime | None


YOURSELF = "You cannot do this to your own account. Ask another administrator."
OWNER = "The owner's account cannot be deactivated."


class PeopleAccounts:
    def __init__(
        self,
        *,
        accounts: AccountStore,
        events: AuthEventLog,
        settings: SignInSettingsStore,
        outbox: OutboxWriter,
        audit: AuditLog,
        policy: SignInPolicy,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._accounts = accounts
        self._events = events
        self._settings = settings
        self._outbox = outbox
        self._audit = audit
        self._policy = policy
        self._clock = clock or utcnow

    async def _record(self, actor: AdminActor, action: str, user_id: UUID) -> None:
        await self._audit.record(
            AuditRecord(
                actor_kind=actor.audit_kind,
                actor_id=actor.user_id,
                action=action,
                target_type="person",
                target_id=str(user_id),
            )
        )

    async def _existing(self, user_id: UUID) -> Account:
        account = await self._accounts.get(user_id)
        if account is None or account.role is None:
            raise NotFoundError("member not found")
        return account

    async def _locked(self, account: Account, *, failures: int, now: datetime) -> bool:
        """The same count sign-in makes: wrong passwords (or wrong codes) since the window
        began, a reset or an unlock."""
        window_start = now - self._policy.window
        email_subject = hash_key(account.email)
        code_subject = hash_key(f"mfa:{account.user_id}")
        since = window_start
        for event_type, subject in (
            (PASSWORD_RESET, email_subject),
            (ACCOUNT_UNLOCKED, email_subject),
        ):
            latest = await self._events.latest(event_type=event_type, subject_hash=subject)
            if latest is not None and latest > since:
                since = latest
        wrong = await self._events.count_since(
            event_type=LOGIN_FAILED, since=since, subject_hash=email_subject
        )
        if wrong >= failures:
            return True
        code_since = window_start
        latest = await self._events.latest(event_type=ACCOUNT_UNLOCKED, subject_hash=code_subject)
        if latest is not None and latest > code_since:
            code_since = latest
        codes = await self._events.count_since(
            event_type=MFA_FAILED, since=code_since, subject_hash=code_subject
        )
        return codes >= failures

    async def _failures(self, tenant_id: UUID) -> int:
        return lockout_for(
            await self._settings.get(tenant_id), self._policy.max_failures_per_account
        )

    async def _view(
        self,
        account: Account,
        *,
        failures: int,
        now: datetime,
        two_step: builtins.set[UUID],
        signed_in: dict[UUID, datetime],
    ) -> AccountView:
        return AccountView(
            account=account,
            status="active" if account.active else "deactivated",
            locked=account.active and await self._locked(account, failures=failures, now=now),
            two_step=account.user_id in two_step,
            last_signed_in_at=signed_in.get(account.user_id),
        )

    async def list(self, actor: AdminActor, tenant_id: UUID) -> builtins.list[AccountView]:
        actor.require_administrator()
        now = self._clock()
        failures = await self._failures(tenant_id)
        accounts = [item for item in await self._accounts.accounts() if item.role is not None]
        ids = [item.user_id for item in accounts]
        two_step = await self._accounts.two_step(ids)
        signed_in = await self._accounts.last_signed_in(ids)
        return [
            await self._view(
                item, failures=failures, now=now, two_step=two_step, signed_in=signed_in
            )
            for item in accounts
        ]

    async def get(self, actor: AdminActor, tenant_id: UUID, user_id: UUID) -> AccountView:
        actor.require_administrator()
        account = await self._existing(user_id)
        return await self._view(
            account,
            failures=await self._failures(tenant_id),
            now=self._clock(),
            two_step=await self._accounts.two_step([user_id]),
            signed_in=await self._accounts.last_signed_in([user_id]),
        )

    def _not_self_or_owner(self, actor: AdminActor, account: Account) -> None:
        if not actor.is_staff and actor.user_id == account.user_id:
            raise PermissionDeniedError(YOURSELF)
        if account.role == "owner":
            raise PermissionDeniedError(OWNER)

    async def deactivate(self, actor: AdminActor, tenant_id: UUID, user_id: UUID) -> AccountView:
        """Stop the person signing in, at once, and keep everything else: their history,
        role, grants and team places, so reactivating gives the same access back."""
        actor.require_administrator()
        account = await self._existing(user_id)
        self._not_self_or_owner(actor, account)
        if not account.active:
            raise ConflictError("this account is already deactivated")
        now = self._clock()
        await self._accounts.set_active(user_id, False, now=now)
        await self._accounts.end_sessions(user_id, now=now)
        await self._record(actor, "people.deactivate", user_id)
        return await self.get(actor, tenant_id, user_id)

    async def reactivate(self, actor: AdminActor, tenant_id: UUID, user_id: UUID) -> AccountView:
        actor.require_administrator()
        account = await self._existing(user_id)
        if account.active:
            raise ConflictError("this account is already active")
        await self._accounts.set_active(user_id, True, now=self._clock())
        await self._record(actor, "people.reactivate", user_id)
        return await self.get(actor, tenant_id, user_id)

    async def send_reset_link(
        self, actor: AdminActor, tenant_id: UUID, user_id: UUID, *, organization_code: str
    ) -> None:
        """Email the person a one-hour link to choose a new password. The administrator never
        sees or sets the password; the worker makes the link when it sends."""
        actor.require_administrator()
        account = await self._existing(user_id)
        if not account.active:
            raise ConflictError("reactivate this account before sending a reset link")
        if not account.verified:
            raise ConflictError("this person has not confirmed their email address yet")
        self._outbox.append(
            tenant_id=tenant_id,
            event_type=PASSWORD_RESET_REQUESTED.type,
            payload={"user_id": str(user_id), "organization": organization_code},
            occurred_at=self._clock(),
        )
        await self._record(actor, "people.reset_link", user_id)

    async def unlock(self, actor: AdminActor, tenant_id: UUID, user_id: UUID) -> AccountView:
        """Lift a lock from wrong passwords or wrong codes before the window ends."""
        actor.require_administrator()
        account = await self._existing(user_id)
        now = self._clock()
        for subject in (hash_key(account.email), hash_key(f"mfa:{account.user_id}")):
            await self._events.record(
                event_type=ACCOUNT_UNLOCKED,
                user_id=user_id,
                subject_hash=subject,
                client_hash="",
                occurred_at=now,
            )
        await self._record(actor, "people.unlock", user_id)
        return await self.get(actor, tenant_id, user_id)


# ---- activity ------------------------------------------------------------------------------

SIGN_IN_LABELS: dict[str, str] = {
    "login_succeeded": "Signed in with a password",
    "login_failed": "Wrong password",
    "login_unverified": "Tried to sign in before confirming their email",
    "login_password_expired": "Tried to sign in with an expired password",
    "logout": "Signed out",
    "logout_all": "Signed out on every device",
    "password_reset": "Chose a new password from a reset link",
    "mfa_passed": "Gave a two-step code",
    "mfa_failed": "Wrong two-step code",
    "passkey_passed": "Signed in with a passkey",
    "passkey_failed": "A passkey was refused",
    "account_unlocked": "An administrator lifted the lock",
    "invitation_accepted": "Accepted the invitation",
    "email_verified": "Confirmed their email address",
}

CHANGE_LABELS: dict[str, str] = {
    "people.invite": "Invited someone",
    "people.role_change": "Role changed",
    "people.remove": "Removed from the organization",
    "people.deactivate": "Account deactivated",
    "people.reactivate": "Account reactivated",
    "people.reset_link": "A password reset link was sent",
    "people.unlock": "Lock lifted",
    "permissions.set": "A permission was set on the person",
    "permissions.clear": "A permission went back to the role's",
    "mfa.authenticator_on": "Turned on an authenticator app",
    "mfa.authenticator_off": "Turned off the authenticator app",
    "mfa.recovery_codes_replaced": "Replaced their recovery codes",
    "mfa.recovery_code_used": "Used a recovery code",
    "passkey.added": "Added a passkey",
    "passkey.removed": "Removed a passkey",
    "team.member_add": "Added to a team",
    "team.member_remove": "Removed from a team",
}

ActivityKind = Literal["sign_in", "change"]


@dataclass(frozen=True, slots=True)
class ActivityEntry:
    at: datetime
    kind: ActivityKind
    label: str
    # Who made a change, when it was someone else (or staff); None for the person's own.
    by_user_id: UUID | None
    by_staff: bool


MAX_ACTIVITY = 200


class PersonActivity:
    """A person's sign-ins and the changes made by them or to them, newest first. Shows
    labels only: never an address, a password or a code."""

    def __init__(self, *, accounts: AccountStore, source: ActivitySource) -> None:
        self._accounts = accounts
        self._source = source

    async def activity(
        self,
        actor: AdminActor,
        tenant_id: UUID,
        user_id: UUID,
        *,
        limit: int = 100,
        since: datetime | None = None,
    ) -> builtins.list[ActivityEntry]:
        actor.require_administrator()
        account = await self._accounts.get(user_id)
        if account is None:
            raise NotFoundError("member not found")
        size = max(1, min(limit, MAX_ACTIVITY))
        entries: builtins.list[ActivityEntry] = [
            ActivityEntry(
                at=event.at,
                kind="sign_in",
                label=SIGN_IN_LABELS.get(event.event_type, event.event_type.replace("_", " ")),
                by_user_id=None,
                by_staff=False,
            )
            for event in await self._source.sign_ins(user_id, limit=size)
        ]
        for change in await self._source.changes(user_id, limit=size):
            about_them = change.target_type == "person" and change.target_id == str(user_id)
            label = CHANGE_LABELS.get(change.action, change.action)
            if not about_them and change.action.startswith(("people.", "permissions.", "team.")):
                label = f"{label} (by them, for someone else)"
            by_other = change.actor_id is not None and change.actor_id != user_id
            entries.append(
                ActivityEntry(
                    at=change.at,
                    kind="change",
                    label=label,
                    by_user_id=change.actor_id if by_other else None,
                    by_staff=change.actor_kind == "staff",
                )
            )
        if since is not None:
            entries = [item for item in entries if item.at >= since]
        entries.sort(key=lambda item: item.at, reverse=True)
        return entries[:size]


# ---- sign-in settings ----------------------------------------------------------------------


class OrganizationSignIn:
    def __init__(
        self,
        *,
        settings: SignInSettingsStore,
        audit: AuditLog,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._settings = settings
        self._audit = audit
        self._clock = clock or utcnow

    async def get(self, actor: AdminActor, tenant_id: UUID) -> SignInSettings:
        actor.require_administrator()
        return await self._settings.get(tenant_id) or SignInSettings()

    async def save(
        self,
        actor: AdminActor,
        tenant_id: UUID,
        *,
        require_two_step: bool,
        session_hours: int | None,
        lockout_failures: int | None,
        password_max_days: int | None = None,
    ) -> SignInSettings:
        actor.require_administrator()
        before = await self._settings.get(tenant_id) or SignInSettings()
        wanted = check_settings(
            require_two_step=require_two_step,
            session_hours=session_hours,
            lockout_failures=lockout_failures,
            password_max_days=password_max_days,
        )
        now = self._clock()
        await self._settings.save(tenant_id, wanted, by=actor.user_id, now=now)
        detail: dict[str, str | int | bool | None] = {}
        if before.require_two_step != wanted.require_two_step:
            detail["require_two_step"] = wanted.require_two_step
        if before.session_hours != wanted.session_hours:
            detail["session_hours"] = wanted.session_hours
        if before.lockout_failures != wanted.lockout_failures:
            detail["lockout_failures"] = wanted.lockout_failures
        if before.password_max_days != wanted.password_max_days:
            detail["password_max_days"] = wanted.password_max_days
        if detail:
            await self._audit.record(
                AuditRecord(
                    actor_kind=actor.audit_kind,
                    actor_id=actor.user_id,
                    action="sign_in_settings.change",
                    target_type="organization",
                    target_id=str(tenant_id),
                    detail=detail,
                )
            )
        return replace(wanted, updated_at=now, updated_by=actor.user_id)
