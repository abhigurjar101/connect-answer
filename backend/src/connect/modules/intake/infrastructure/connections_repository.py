"""A client's fax route, Parachute and its websites' switches, in `intake_connections`
(t_0054, t_0059).

Business data only: the route, when it was chosen, Parachute on or off, the feed's cursor
and the last pull's counts and problem in plain words; Bonafide, myCGS and Noridian on or
off (NULL: never chosen); and for each website who last changed its login and when, and
its last sign-in test's outcome. The vendors' accounts and every portal login are in the
secret store, never here.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Integer, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.intake.domain.connections import (
    FAX_ROUTES,
    SITES,
    Connections,
    FaxRoute,
    SiteLog,
    outcome_of,
)
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class IntakeConnectionsRow(Base):
    __tablename__ = "intake_connections"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    fax_route: Mapped[str] = mapped_column(Text, nullable=False)
    fax_started_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    parachute_on: Mapped[bool] = mapped_column(Boolean, nullable=False)
    parachute_cursor: Mapped[str] = mapped_column(Text, nullable=False)
    last_pull_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    last_pull_taken: Mapped[int] = mapped_column(Integer, nullable=False)
    last_pull_waiting: Mapped[int] = mapped_column(Integer, nullable=False)
    last_problem: Mapped[str] = mapped_column(Text, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    bonafide_on: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    mycgs_on: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    noridian_on: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    site_logs: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


def _time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _uuid(value: object) -> UUID | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return UUID(value)
    except ValueError:
        return None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _str(value: UUID | None) -> str | None:
    return str(value) if value is not None else None


def logs_of(raw: Mapping[str, Any] | None) -> dict[str, SiteLog]:
    found: dict[str, SiteLog] = {}
    for site in SITES:
        item = (raw or {}).get(site)
        if not isinstance(item, dict):
            continue
        values = cast(dict[str, Any], item)
        pictures = values.get("test_pictures", 0)
        found[site] = SiteLog(
            login_changed_at=_time(values.get("login_changed_at")),
            login_changed_by=_uuid(values.get("login_changed_by")),
            test_at=_time(values.get("test_at")),
            test_by=_uuid(values.get("test_by")),
            test_outcome=outcome_of(str(values.get("test_outcome") or "")),
            test_run_id=_uuid(values.get("test_run_id")),
            test_pictures=pictures if isinstance(pictures, int) else 0,
            permission_confirmed_at=_time(values.get("permission_confirmed_at")),
            permission_confirmed_by=_uuid(values.get("permission_confirmed_by")),
        )
    return found


def logs_json(logs: Mapping[str, SiteLog]) -> dict[str, Any]:
    return {
        site: {
            "login_changed_at": _iso(log.login_changed_at),
            "login_changed_by": _str(log.login_changed_by),
            "test_at": _iso(log.test_at),
            "test_by": _str(log.test_by),
            "test_outcome": log.test_outcome,
            "test_run_id": _str(log.test_run_id),
            "test_pictures": log.test_pictures,
            "permission_confirmed_at": _iso(log.permission_confirmed_at),
            "permission_confirmed_by": _str(log.permission_confirmed_by),
        }
        for site, log in logs.items()
        if site in SITES
    }


class SqlConnections:
    """`ConnectionStore` on a tenant's session."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def connections(self, tenant_id: UUID) -> Connections:
        row = await self._session.get(IntakeConnectionsRow, tenant_id)
        if row is None:
            return Connections(tenant_id=tenant_id)
        route: FaxRoute = "mailbox"
        for known in FAX_ROUTES:
            if known == row.fax_route:
                route = known
        return Connections(
            tenant_id=row.tenant_id,
            fax_route=route,
            fax_started_at=row.fax_started_at,
            parachute_on=row.parachute_on,
            parachute_cursor=row.parachute_cursor,
            last_pull_at=row.last_pull_at,
            last_pull_taken=row.last_pull_taken,
            last_pull_waiting=row.last_pull_waiting,
            last_problem=row.last_problem,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
            bonafide_on=row.bonafide_on,
            mycgs_on=row.mycgs_on,
            noridian_on=row.noridian_on,
            site_logs=logs_of(row.site_logs),
        )

    async def save_connections(self, connections: Connections) -> None:
        row = await self._session.get(IntakeConnectionsRow, connections.tenant_id)
        if row is None:
            row = IntakeConnectionsRow(tenant_id=connections.tenant_id)
            self._session.add(row)
        row.fax_route = connections.fax_route
        row.fax_started_at = connections.fax_started_at
        row.parachute_on = connections.parachute_on
        row.parachute_cursor = connections.parachute_cursor
        row.last_pull_at = connections.last_pull_at
        row.last_pull_taken = connections.last_pull_taken
        row.last_pull_waiting = connections.last_pull_waiting
        row.last_problem = connections.last_problem
        row.updated_by = connections.updated_by
        row.updated_at = connections.updated_at
        row.bonafide_on = connections.bonafide_on
        row.mycgs_on = connections.mycgs_on
        row.noridian_on = connections.noridian_on
        row.site_logs = logs_json(connections.site_logs)
        await self._session.flush()
