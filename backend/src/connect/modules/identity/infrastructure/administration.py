"""Teams, accounts, sign-in settings and activity, in the organization's own database (t_0072).

Plain SQL on the tenant session: these tables sit next to `app_user` and `user_role`, and
each query reads one organization's database only (D30).
"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.application.administration import (
    Account,
    AuditEvent,
    SignInEvent,
)
from connect.modules.identity.domain.sign_in_settings import SignInSettings
from connect.modules.identity.domain.teams import Team, TeamMember
from connect.platform.cache import SESSION, note_change
from connect.platform.common.errors import ConflictError

_TEAM_COLUMNS = "id, tenant_id, name, description, manager_user_id, active, created_at, updated_at"
_SAME_NAME = ConflictError("another team already has this name")


def _team(row: Any) -> Team:
    (team_id, tenant_id, name, description, manager, active, created_at, updated_at) = row
    return Team(
        id=team_id,
        tenant_id=tenant_id,
        name=str(name),
        description=str(description),
        manager_user_id=manager,
        active=bool(active),
        created_at=created_at,
        updated_at=updated_at,
    )


class SqlTeamStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list(self, tenant_id: UUID) -> builtins.list[Team]:
        rows = await self._session.execute(
            text(f"SELECT {_TEAM_COLUMNS} FROM identity_teams WHERE tenant_id = :tenant"),
            {"tenant": tenant_id},
        )
        return [_team(tuple(row)) for row in rows]

    async def get(self, tenant_id: UUID, team_id: UUID) -> Team | None:
        row = (
            await self._session.execute(
                text(
                    f"SELECT {_TEAM_COLUMNS} FROM identity_teams"
                    " WHERE tenant_id = :tenant AND id = :id"
                ),
                {"tenant": tenant_id, "id": team_id},
            )
        ).first()
        return None if row is None else _team(tuple(row))

    async def _write(self, sql: str, team: Team) -> None:
        try:
            async with self._session.begin_nested():
                await self._session.execute(
                    text(sql),
                    {
                        "id": team.id,
                        "tenant": team.tenant_id,
                        "name": team.name,
                        "description": team.description,
                        "manager": team.manager_user_id,
                        "active": team.active,
                        "created": team.created_at,
                        "updated": team.updated_at,
                    },
                )
        except IntegrityError as exc:
            raise _SAME_NAME from exc

    async def add(self, team: Team) -> None:
        await self._write(
            "INSERT INTO identity_teams (id, tenant_id, name, description, manager_user_id,"
            " active, created_at, updated_at) VALUES (:id, :tenant, :name, :description,"
            " :manager, :active, :created, :updated)",
            team,
        )

    async def save(self, team: Team) -> None:
        await self._write(
            "UPDATE identity_teams SET name = :name, description = :description,"
            " manager_user_id = :manager, active = :active, updated_at = :updated"
            " WHERE id = :id AND tenant_id = :tenant",
            team,
        )

    async def creators(self) -> dict[UUID, tuple[UUID | None, str]]:
        """Who made each team, from the audit log's `team.create` entries: the person and
        whether they were a person of the organization or staff."""
        rows = await self._session.execute(
            text(
                "SELECT target_id, actor_id, actor_kind FROM audit_entry"
                " WHERE action = 'team.create' AND target_type = 'team'"
            )
        )
        found: dict[UUID, tuple[UUID | None, str]] = {}
        for target, actor, kind in rows:
            try:
                found[UUID(str(target))] = (actor, str(kind))
            except ValueError:
                continue
        return found

    async def members(self, team_ids: Sequence[UUID] | None = None) -> builtins.list[TeamMember]:
        if team_ids is not None and not team_ids:
            return []
        sql = "SELECT team_id, user_id, added_at, added_by FROM identity_team_members"
        params: dict[str, object] = {}
        if team_ids is not None:
            sql += " WHERE team_id = ANY(:teams)"
            params["teams"] = list(team_ids)
        rows = await self._session.execute(text(sql + " ORDER BY added_at"), params)
        return [
            TeamMember(team_id=team, user_id=user, added_at=added_at, added_by=added_by)
            for team, user, added_at, added_by in rows
        ]

    async def add_member(self, member: TeamMember) -> bool:
        result = await self._session.execute(
            text(
                "INSERT INTO identity_team_members (team_id, user_id, added_at, added_by)"
                " VALUES (:team, :user, :at, :by) ON CONFLICT DO NOTHING"
            ),
            {
                "team": member.team_id,
                "user": member.user_id,
                "at": member.added_at,
                "by": member.added_by,
            },
        )
        return bool(getattr(result, "rowcount", 0))

    async def remove_member(self, team_id: UUID, user_id: UUID) -> bool:
        result = await self._session.execute(
            text("DELETE FROM identity_team_members WHERE team_id = :team AND user_id = :user"),
            {"team": team_id, "user": user_id},
        )
        return bool(getattr(result, "rowcount", 0))


_ACCOUNT = (
    "SELECT u.id, u.email, u.full_name, ur.role, u.status, u.email_verified_at,"
    " u.deactivated_at, u.created_at FROM app_user u LEFT JOIN user_role ur ON ur.user_id = u.id"
)


def _account(row: Any) -> Account:
    user_id, email, full_name, role, status, verified_at, deactivated_at, created_at = row
    return Account(
        user_id=user_id,
        email=str(email),
        full_name=str(full_name),
        role=None if role is None else str(role),
        active=status == "active",
        verified=verified_at is not None,
        deactivated_at=deactivated_at,
        created_at=created_at,
    )


class SqlAccountStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def accounts(self) -> builtins.list[Account]:
        rows = await self._session.execute(text(_ACCOUNT + " ORDER BY lower(u.full_name), u.email"))
        return [_account(tuple(row)) for row in rows]

    async def get(self, user_id: UUID) -> Account | None:
        row = (
            await self._session.execute(text(_ACCOUNT + " WHERE u.id = :user"), {"user": user_id})
        ).first()
        return None if row is None else _account(tuple(row))

    async def set_active(self, user_id: UUID, active: bool, *, now: datetime) -> None:
        await self._session.execute(
            text(
                "UPDATE app_user SET status = :status, deactivated_at = :deactivated,"
                " updated_at = :now WHERE id = :user"
            ),
            {
                "status": "active" if active else "disabled",
                "deactivated": None if active else now,
                "now": now,
                "user": user_id,
            },
        )
        note_change(self._session, SESSION, str(user_id))

    async def end_sessions(self, user_id: UUID, *, now: datetime) -> None:
        # The API also refuses a deactivated person on their next request: the principal is
        # read from this database every time.
        await self._session.execute(
            text(
                "UPDATE user_session SET revoked_at = :now"
                " WHERE user_id = :user AND revoked_at IS NULL"
            ),
            {"now": now, "user": user_id},
        )

    async def two_step(self, user_ids: Sequence[UUID]) -> builtins.set[UUID]:
        if not user_ids:
            return set()
        rows = await self._session.execute(
            text(
                "SELECT user_id FROM user_mfa_factor"
                " WHERE user_id = ANY(:users) AND confirmed_at IS NOT NULL"
                " UNION SELECT user_id FROM user_passkey WHERE user_id = ANY(:users)"
            ),
            {"users": list(user_ids)},
        )
        return {row for row in rows.scalars()}

    async def last_signed_in(self, user_ids: Sequence[UUID]) -> dict[UUID, datetime]:
        if not user_ids:
            return {}
        rows = await self._session.execute(
            text(
                "SELECT user_id, max(occurred_at) FROM auth_event"
                " WHERE user_id = ANY(:users)"
                " AND event_type IN ('login_succeeded', 'passkey_passed')"
                " GROUP BY user_id"
            ),
            {"users": list(user_ids)},
        )
        return {user: at for user, at in rows}


class SqlSignInSettingsStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID) -> SignInSettings | None:
        row = (
            await self._session.execute(
                text(
                    "SELECT require_two_step, session_hours, lockout_failures, updated_at,"
                    " updated_by, password_max_days FROM identity_sign_in_settings"
                    " WHERE tenant_id = :tenant"
                ),
                {"tenant": tenant_id},
            )
        ).first()
        if row is None:
            return None
        two_step, hours, failures, updated_at, updated_by, max_days = row
        return SignInSettings(
            require_two_step=bool(two_step),
            session_hours=None if hours is None else int(hours),
            lockout_failures=None if failures is None else int(failures),
            password_max_days=None if max_days is None else int(max_days),
            updated_at=updated_at,
            updated_by=updated_by,
        )

    async def save(
        self, tenant_id: UUID, settings: SignInSettings, *, by: UUID, now: datetime
    ) -> None:
        await self._session.execute(
            text(
                "INSERT INTO identity_sign_in_settings (tenant_id, require_two_step,"
                " session_hours, lockout_failures, updated_at, updated_by, password_max_days)"
                " VALUES (:tenant, :two_step, :hours, :failures, :now, :by, :max_days)"
                " ON CONFLICT (tenant_id) DO UPDATE SET"
                " require_two_step = EXCLUDED.require_two_step,"
                " session_hours = EXCLUDED.session_hours,"
                " lockout_failures = EXCLUDED.lockout_failures,"
                " password_max_days = EXCLUDED.password_max_days,"
                " updated_at = EXCLUDED.updated_at, updated_by = EXCLUDED.updated_by"
            ),
            {
                "tenant": tenant_id,
                "two_step": settings.require_two_step,
                "hours": settings.session_hours,
                "failures": settings.lockout_failures,
                "max_days": settings.password_max_days,
                "now": now,
                "by": by,
            },
        )


async def organization_sign_in_settings(session: AsyncSession) -> SignInSettings | None:
    """The one organization's settings in this database, for the sign-in step, which knows
    the database but not yet a tenant id worth trusting."""
    row = (
        await session.execute(
            text(
                "SELECT require_two_step, session_hours, lockout_failures, password_max_days"
                " FROM identity_sign_in_settings LIMIT 1"
            )
        )
    ).first()
    if row is None:
        return None
    two_step, hours, failures, max_days = row
    return SignInSettings(
        require_two_step=bool(two_step),
        session_hours=None if hours is None else int(hours),
        lockout_failures=None if failures is None else int(failures),
        password_max_days=None if max_days is None else int(max_days),
    )


class SqlActivitySource:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def sign_ins(self, user_id: UUID, *, limit: int) -> builtins.list[SignInEvent]:
        rows = await self._session.execute(
            text(
                "SELECT occurred_at, event_type FROM auth_event WHERE user_id = :user"
                " ORDER BY occurred_at DESC LIMIT :limit"
            ),
            {"user": user_id, "limit": limit},
        )
        return [SignInEvent(at=at, event_type=str(kind)) for at, kind in rows]

    async def changes(self, user_id: UUID, *, limit: int) -> builtins.list[AuditEvent]:
        rows = await self._session.execute(
            text(
                "SELECT occurred_at, action, actor_id, actor_kind, target_type, target_id"
                " FROM audit_entry WHERE (target_type = 'person' AND target_id = :target)"
                " OR actor_id = :user ORDER BY chain_seq DESC LIMIT :limit"
            ),
            {"target": str(user_id), "user": user_id, "limit": limit},
        )
        return [
            AuditEvent(
                at=at,
                action=str(action),
                actor_id=actor,
                actor_kind=str(kind),
                target_type=str(target_type),
                target_id=str(target_id),
            )
            for at, action, actor, kind, target_type, target_id in rows
        ]
