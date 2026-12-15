"""An organization's administrators look after its people: teams and their managers,
deactivating and reactivating accounts, reset links, unlocking, a person's activity, and
the organization's sign-in settings.

Every route names the organization in the path. Looking needs `organization.people` read,
changing it write (D35), and the use cases also ask for an owner or administrator, as the
Users page does. Staff pass the permission check, as on every client route.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import text

from connect.modules.identity.api.dependencies import IdentityRuntime, get_runtime
from connect.modules.identity.application.administration import (
    AccountView,
    ActivityEntry,
    AdminActor,
    OrganizationSignIn,
    PeopleAccounts,
    PersonActivity,
    TeamDirectory,
    Teams,
    TeamView,
)
from connect.modules.identity.domain.sign_in_settings import (
    PASSWORD_DAYS,
    SESSION_HOURS,
    SignInSettings,
)
from connect.modules.identity.infrastructure.administration import (
    SqlAccountStore,
    SqlActivitySource,
    SqlSignInSettingsStore,
    SqlTeamStore,
)
from connect.modules.identity.infrastructure.repository import SqlAuthEventLog
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import needs
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import ORGANIZATION_PEOPLE, WORKQUEUE_SEE, Level
from connect.platform.security.policies import require_tenant_access

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["people administration"])

SEE = needs(ORGANIZATION_PEOPLE, Level.READ, staff=True)
CHANGE = needs(ORGANIZATION_PEOPLE, Level.WRITE, staff=True)


@dataclass(frozen=True, slots=True)
class Admin:
    actor: AdminActor
    tenant_id: UUID
    organization_code: str
    teams: Teams
    accounts: PeopleAccounts
    activity: PersonActivity
    sign_in: OrganizationSignIn
    names: SqlAccountStore
    directory: TeamDirectory
    team_store: SqlTeamStore


async def get_admin(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[IdentityRuntime, Depends(get_runtime)],
) -> AsyncIterator[Admin]:
    require_tenant_access(principal, tenant_id)
    databases = get_databases(settings)
    record = await databases.registry.by_id(tenant_id)
    async with databases.tenant(tenant_id) as session:
        try:
            if principal.kind == "staff":
                actor = AdminActor(user_id=principal.user_id, is_staff=True, role=None)
            else:
                role = await session.scalar(
                    text("SELECT role FROM user_role WHERE user_id = :user"),
                    {"user": principal.user_id},
                )
                if role is None:
                    raise PermissionDeniedError("tenant access denied")
                actor = AdminActor(user_id=principal.user_id, is_staff=False, role=str(role))
            accounts = SqlAccountStore(session)
            audit = SqlAuditLog(session)
            settings_store = SqlSignInSettingsStore(session)
            team_store = SqlTeamStore(session)
            yield Admin(
                actor=actor,
                tenant_id=tenant_id,
                organization_code=record.code,
                teams=Teams(teams=team_store, accounts=accounts, audit=audit),
                accounts=PeopleAccounts(
                    accounts=accounts,
                    events=SqlAuthEventLog(session),
                    settings=settings_store,
                    outbox=SqlOutbox(session),
                    audit=audit,
                    policy=runtime.policy,
                ),
                activity=PersonActivity(accounts=accounts, source=SqlActivitySource(session)),
                sign_in=OrganizationSignIn(settings=settings_store, audit=audit),
                names=accounts,
                directory=TeamDirectory(team_store),
                team_store=team_store,
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


AdminDep = Annotated[Admin, Depends(get_admin)]


# ---- teams ---------------------------------------------------------------------------------


class TeamPersonModel(BaseModel):
    user_id: UUID
    full_name: str
    email: str
    active: bool


class TeamModel(BaseModel):
    id: UUID
    name: str
    description: str
    active: bool
    manager: TeamPersonModel | None
    members: list[TeamPersonModel]
    created_at: datetime
    updated_at: datetime
    created_by: UUID | None
    """Who made the team, from the audit log; None when it was not recorded."""
    created_by_name: str
    """Their name, "Connect Answer staff" for staff, or empty."""


async def _people(admin: Admin) -> dict[UUID, TeamPersonModel]:
    return {
        item.user_id: TeamPersonModel(
            user_id=item.user_id, full_name=item.full_name, email=item.email, active=item.active
        )
        for item in await admin.names.accounts()
    }


def _unknown(user_id: UUID) -> TeamPersonModel:
    return TeamPersonModel(user_id=user_id, full_name="", email="", active=False)


async def _one(admin: Admin, view: TeamView) -> TeamModel:
    return _team(view, await _people(admin), await admin.team_store.creators())


def _team(
    view: TeamView,
    people: dict[UUID, TeamPersonModel],
    creators: dict[UUID, tuple[UUID | None, str]],
) -> TeamModel:
    team = view.team
    members = [people.get(item) or _unknown(item) for item in view.members]
    members.sort(key=lambda item: (item.full_name or item.email).lower())
    manager = team.manager_user_id
    creator_id, creator_kind = creators.get(team.id, (None, ""))
    creator = people.get(creator_id) if creator_id else None
    return TeamModel(
        created_by=creator_id,
        created_by_name=(
            "Connect Answer staff"
            if creator_kind == "staff"
            else (creator.full_name or creator.email)
            if creator
            else ""
        ),
        id=team.id,
        name=team.name,
        description=team.description,
        active=team.active,
        manager=None if manager is None else people.get(manager) or _unknown(manager),
        members=members,
        created_at=team.created_at,
        updated_at=team.updated_at,
    )


class TeamBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    manager_user_id: UUID | None = None


class TeamChoiceModel(BaseModel):
    id: UUID
    name: str
    mine: bool
    """The person is in the team or manages it."""


@router.get("/team-choices", **needs(WORKQUEUE_SEE, Level.READ))
async def team_choices(admin: AdminDep) -> list[TeamChoiceModel]:
    """The active teams by name, for anyone who gives work to a team (the work queue). No
    members or managers: only owners and administrators see those."""
    teams = await admin.directory.names(admin.tenant_id, active_only=True)
    mine = await admin.directory.teams_of(admin.tenant_id, admin.actor.user_id)
    return sorted(
        (TeamChoiceModel(id=key, name=name, mine=key in mine) for key, name in teams.items()),
        key=lambda item: (not item.mine, item.name.lower()),
    )


@router.get("/teams", **SEE)
async def list_teams(admin: AdminDep) -> list[TeamModel]:
    """Every team, active ones first, with its manager and members."""
    people = await _people(admin)
    creators = await admin.team_store.creators()
    return [
        _team(item, people, creators)
        for item in await admin.teams.list(admin.actor, admin.tenant_id)
    ]


@router.post("/teams", status_code=201, **CHANGE)
async def create_team(body: TeamBody, admin: AdminDep) -> TeamModel:
    view = await admin.teams.create(
        admin.actor,
        admin.tenant_id,
        name=body.name,
        description=body.description,
        manager_user_id=body.manager_user_id,
    )
    return await _one(admin, view)


@router.get("/teams/{team_id}", **SEE)
async def get_team(team_id: UUID, admin: AdminDep) -> TeamModel:
    view = await admin.teams.get(admin.actor, admin.tenant_id, team_id)
    return await _one(admin, view)


@router.put("/teams/{team_id}", **CHANGE)
async def change_team(team_id: UUID, body: TeamBody, admin: AdminDep) -> TeamModel:
    """Rename or describe the team, or change or clear its manager."""
    view = await admin.teams.change(
        admin.actor,
        admin.tenant_id,
        team_id,
        name=body.name,
        description=body.description,
        manager_user_id=body.manager_user_id,
    )
    return await _one(admin, view)


@router.post("/teams/{team_id}/deactivate", **CHANGE)
async def deactivate_team(team_id: UUID, admin: AdminDep) -> TeamModel:
    """Keep the team and its members, but stop it widening anyone's view or taking work."""
    view = await admin.teams.set_active(admin.actor, admin.tenant_id, team_id, False)
    return await _one(admin, view)


@router.post("/teams/{team_id}/reactivate", **CHANGE)
async def reactivate_team(team_id: UUID, admin: AdminDep) -> TeamModel:
    view = await admin.teams.set_active(admin.actor, admin.tenant_id, team_id, True)
    return await _one(admin, view)


@router.put("/teams/{team_id}/members/{user_id}", **CHANGE)
async def add_team_member(team_id: UUID, user_id: UUID, admin: AdminDep) -> TeamModel:
    view = await admin.teams.add_member(admin.actor, admin.tenant_id, team_id, user_id)
    return await _one(admin, view)


@router.delete("/teams/{team_id}/members/{user_id}", **CHANGE)
async def remove_team_member(team_id: UUID, user_id: UUID, admin: AdminDep) -> TeamModel:
    view = await admin.teams.remove_member(admin.actor, admin.tenant_id, team_id, user_id)
    return await _one(admin, view)


# ---- accounts ------------------------------------------------------------------------------


class AccountModel(BaseModel):
    user_id: UUID
    status: Literal["active", "deactivated"]
    deactivated_at: datetime | None
    locked: bool
    """Too many wrong passwords or codes inside the window: an administrator can unlock."""
    two_step: bool
    """The person has an authenticator app or a passkey."""
    verified: bool
    last_signed_in_at: datetime | None
    created_at: datetime | None
    """When the account was made."""

    @classmethod
    def of(cls, view: AccountView) -> AccountModel:
        return cls(
            user_id=view.account.user_id,
            status=view.status,
            deactivated_at=view.account.deactivated_at,
            locked=view.locked,
            two_step=view.two_step,
            verified=view.account.verified,
            last_signed_in_at=view.last_signed_in_at,
            created_at=view.account.created_at,
        )


@router.get("/accounts", **SEE)
async def list_accounts(admin: AdminDep) -> list[AccountModel]:
    """Each person's account state, beside the Users page's members and roles."""
    return [
        AccountModel.of(item) for item in await admin.accounts.list(admin.actor, admin.tenant_id)
    ]


@router.get("/accounts/{user_id}", **SEE)
async def get_account(user_id: UUID, admin: AdminDep) -> AccountModel:
    return AccountModel.of(await admin.accounts.get(admin.actor, admin.tenant_id, user_id))


@router.post("/accounts/{user_id}/deactivate", **CHANGE)
async def deactivate_account(user_id: UUID, admin: AdminDep) -> AccountModel:
    """The person cannot sign in and loses access at once. Their history, role, grants and
    teams are kept, so reactivating gives the same access back."""
    return AccountModel.of(await admin.accounts.deactivate(admin.actor, admin.tenant_id, user_id))


@router.post("/accounts/{user_id}/reactivate", **CHANGE)
async def reactivate_account(user_id: UUID, admin: AdminDep) -> AccountModel:
    return AccountModel.of(await admin.accounts.reactivate(admin.actor, admin.tenant_id, user_id))


@router.post("/accounts/{user_id}/reset-link", status_code=202, **CHANGE)
async def send_reset_link(user_id: UUID, admin: AdminDep) -> None:
    """Email the person a one-hour link to choose a new password themselves."""
    await admin.accounts.send_reset_link(
        admin.actor, admin.tenant_id, user_id, organization_code=admin.organization_code
    )


@router.post("/accounts/{user_id}/unlock", **CHANGE)
async def unlock_account(user_id: UUID, admin: AdminDep) -> AccountModel:
    """Lift a lock from wrong passwords or codes before it ends by itself."""
    return AccountModel.of(await admin.accounts.unlock(admin.actor, admin.tenant_id, user_id))


class PersonActivityModel(BaseModel):
    at: datetime
    kind: Literal["sign_in", "change"]
    label: str
    by_user_id: UUID | None
    by_name: str
    """Who made a change about this person, when it was someone else."""
    by_staff: bool

    @classmethod
    def of(cls, entry: ActivityEntry, names: dict[UUID, str]) -> PersonActivityModel:
        return cls(
            at=entry.at,
            kind=entry.kind,
            label=entry.label,
            by_user_id=entry.by_user_id,
            by_name=(
                "Connect Answer staff"
                if entry.by_staff
                else names.get(entry.by_user_id, "")
                if entry.by_user_id
                else ""
            ),
            by_staff=entry.by_staff,
        )


@router.get("/accounts/{user_id}/activity", **SEE)
async def account_activity(
    user_id: UUID,
    admin: AdminDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    since: datetime | None = None,
) -> list[PersonActivityModel]:
    """The person's sign-ins and the changes made by them or about them, newest first.
    Labels only: no address, password or code is shown."""
    entries = await admin.activity.activity(
        admin.actor, admin.tenant_id, user_id, limit=limit, since=since
    )
    names = {item.user_id: item.full_name or item.email for item in await admin.names.accounts()}
    return [PersonActivityModel.of(item, names) for item in entries]


# ---- sign-in settings ----------------------------------------------------------------------


class SignInSettingsModel(BaseModel):
    require_two_step: bool
    session_hours: int | None
    """None follows the platform (`platform_session_hours`)."""
    lockout_failures: int | None
    """None follows the platform (`platform_lockout_failures`)."""
    platform_session_hours: int
    platform_lockout_failures: int
    lockout_minutes: int
    session_hour_choices: list[int]
    password_max_days: int | None
    """None: passwords never expire (the default)."""
    password_day_choices: list[int]
    updated_at: datetime | None


class SignInSettingsBody(BaseModel):
    require_two_step: bool
    session_hours: int | None = None
    lockout_failures: int | None = Field(default=None, ge=3, le=10)
    password_max_days: int | None = None


def _settings(
    found: SignInSettings, settings: Settings, runtime: IdentityRuntime
) -> SignInSettingsModel:
    platform_hours = settings.bff_session_absolute_hours
    return SignInSettingsModel(
        require_two_step=found.require_two_step,
        session_hours=found.session_hours,
        lockout_failures=found.lockout_failures,
        platform_session_hours=platform_hours,
        platform_lockout_failures=runtime.policy.max_failures_per_account,
        lockout_minutes=int(runtime.policy.window.total_seconds() // 60),
        session_hour_choices=[item for item in SESSION_HOURS if item <= platform_hours],
        password_max_days=found.password_max_days,
        password_day_choices=list(PASSWORD_DAYS),
        updated_at=found.updated_at,
    )


@router.get("/sign-in-settings", **SEE)
async def get_sign_in_settings(
    admin: AdminDep,
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[IdentityRuntime, Depends(get_runtime)],
) -> SignInSettingsModel:
    return _settings(await admin.sign_in.get(admin.actor, admin.tenant_id), settings, runtime)


@router.put("/sign-in-settings", **CHANGE)
async def save_sign_in_settings(
    body: SignInSettingsBody,
    admin: AdminDep,
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[IdentityRuntime, Depends(get_runtime)],
) -> SignInSettingsModel:
    """Takes effect at each person's next sign-in. Two-step sign-in asks anyone without an
    authenticator app or a passkey to set one up then."""
    saved = await admin.sign_in.save(
        admin.actor,
        admin.tenant_id,
        require_two_step=body.require_two_step,
        session_hours=body.session_hours,
        lockout_failures=body.lockout_failures,
        password_max_days=body.password_max_days,
    )
    return _settings(saved, settings, runtime)
