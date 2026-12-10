"""The resupply employee's tables (t_0099): its settings, its attempts with why each was
allowed, what it noted on each cycle (once per key) and the one-order-per-key claims. Ids,
codes and our own reason lines only; no patient detail."""

from __future__ import annotations

import builtins
from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Integer, Text, Uuid, func, select
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.resupply.domain.employee import (
    CHANNELS,
    Activity,
    Attempt,
    AttemptState,
    Channel,
    EmployeeSettings,
    OrderClaim,
    attempt_state_of,
    autonomy_of,
    event_kind_of,
)
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class EmployeeSettingsRow(Base):
    __tablename__ = "resupply_employee_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    autonomy: Mapped[str] = mapped_column(Text, nullable=False)
    channels: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    outbound_on: Mapped[bool] = mapped_column(nullable=False, default=False)
    outbound_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    outbound_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    handoff_role: Mapped[str] = mapped_column(Text, nullable=False, default="")
    questionnaire_set_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    questionnaire_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class EmployeeAttemptRow(Base):
    __tablename__ = "resupply_employee_attempts"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    cycle_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    autonomy: Mapped[str] = mapped_column(Text, nullable=False)
    channel: Mapped[str | None] = mapped_column(Text, nullable=True)
    why: Mapped[str] = mapped_column(Text, nullable=False, default="")
    consent_event_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    decided_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class EmployeeActivityRow(Base):
    __tablename__ = "resupply_employee_activity"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    cycle_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    autonomy: Mapped[str] = mapped_column(Text, nullable=False)
    dedupe_key: Mapped[str] = mapped_column(Text, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False, default="")


class EmployeeOrderClaimRow(Base):
    __tablename__ = "resupply_employee_order_keys"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    cycle_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    period: Mapped[str] = mapped_column(Text, nullable=False)
    codes: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


def _channel(value: str | None) -> Channel | None:
    for channel in CHANNELS:
        if channel == value:
            return channel
    return None


def _settings(row: EmployeeSettingsRow) -> EmployeeSettings:
    kept: list[Channel] = []
    for value in row.channels:
        found = _channel(value)
        if found is not None:
            kept.append(found)
    channels: tuple[Channel, ...] = tuple(kept)
    return EmployeeSettings(
        tenant_id=row.tenant_id,
        autonomy=autonomy_of(row.autonomy),
        channels=channels or ("text", "email"),
        outbound_on=row.outbound_on,
        outbound_by=row.outbound_by,
        outbound_at=row.outbound_at,
        handoff_role=row.handoff_role,
        questionnaire_set_id=row.questionnaire_set_id,
        questionnaire_version=row.questionnaire_version,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


def _attempt(row: EmployeeAttemptRow) -> Attempt:
    return Attempt(
        id=row.id,
        tenant_id=row.tenant_id,
        cycle_id=row.cycle_id,
        contact_id=row.contact_id,
        number=row.number,
        state=attempt_state_of(row.state),
        autonomy=autonomy_of(row.autonomy),
        created_at=row.created_at,
        channel=_channel(row.channel),
        why=row.why,
        consent_event_id=row.consent_event_id,
        decided_by=row.decided_by,
        decided_at=row.decided_at,
        note=row.note,
    )


def _activity(row: EmployeeActivityRow) -> Activity:
    return Activity(
        id=row.id,
        tenant_id=row.tenant_id,
        kind=event_kind_of(row.kind),
        cycle_id=row.cycle_id,
        contact_id=row.contact_id,
        at=row.at,
        autonomy=autonomy_of(row.autonomy),
        dedupe_key=row.dedupe_key,
        code=row.code,
    )


class SqlEmployeeStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def settings(self, tenant_id: UUID) -> EmployeeSettings | None:
        row = await self._session.get(EmployeeSettingsRow, tenant_id)
        return _settings(row) if row is not None else None

    async def save_settings(self, settings: EmployeeSettings) -> None:
        row = await self._session.get(EmployeeSettingsRow, settings.tenant_id)
        if row is None:
            row = EmployeeSettingsRow(tenant_id=settings.tenant_id)
            self._session.add(row)
        row.autonomy = settings.autonomy
        row.channels = list(settings.channels)
        row.outbound_on = settings.outbound_on
        row.outbound_by = settings.outbound_by
        row.outbound_at = settings.outbound_at
        row.handoff_role = settings.handoff_role
        row.questionnaire_set_id = settings.questionnaire_set_id
        row.questionnaire_version = settings.questionnaire_version
        row.updated_at = settings.updated_at
        row.updated_by = settings.updated_by
        await self._session.flush()

    async def attempt_for(self, tenant_id: UUID, cycle_id: UUID, number: int) -> Attempt | None:
        row = await self._session.scalar(
            select(EmployeeAttemptRow)
            .where(
                EmployeeAttemptRow.tenant_id == tenant_id,
                EmployeeAttemptRow.cycle_id == cycle_id,
                EmployeeAttemptRow.number == number,
            )
            .order_by(EmployeeAttemptRow.created_at.desc())
            .limit(1)
        )
        return _attempt(row) if row is not None else None

    async def get_attempt(self, tenant_id: UUID, attempt_id: UUID) -> Attempt | None:
        row = await self._session.get(EmployeeAttemptRow, attempt_id)
        return _attempt(row) if row is not None and row.tenant_id == tenant_id else None

    async def save_attempt(self, attempt: Attempt) -> None:
        row = await self._session.get(EmployeeAttemptRow, attempt.id)
        if row is None:
            row = EmployeeAttemptRow(
                id=attempt.id,
                tenant_id=attempt.tenant_id,
                cycle_id=attempt.cycle_id,
                contact_id=attempt.contact_id,
                created_at=attempt.created_at,
            )
            self._session.add(row)
        row.number = attempt.number
        row.state = attempt.state
        row.autonomy = attempt.autonomy
        row.channel = attempt.channel
        row.why = attempt.why
        row.consent_event_id = attempt.consent_event_id
        row.note = attempt.note
        row.decided_by = attempt.decided_by
        row.decided_at = attempt.decided_at
        await self._session.flush()

    async def attempts(
        self,
        tenant_id: UUID,
        *,
        states: builtins.list[AttemptState],
        cycle_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Attempt], int]:
        where = [EmployeeAttemptRow.tenant_id == tenant_id]
        if states:
            where.append(EmployeeAttemptRow.state.in_(list(states)))
        if cycle_id is not None:
            where.append(EmployeeAttemptRow.cycle_id == cycle_id)
        total = await self._session.scalar(
            select(func.count()).select_from(EmployeeAttemptRow).where(*where)
        )
        rows = await self._session.scalars(
            select(EmployeeAttemptRow)
            .where(*where)
            .order_by(EmployeeAttemptRow.created_at.desc(), EmployeeAttemptRow.id)
            .limit(limit)
            .offset(offset)
        )
        return [_attempt(r) for r in rows], int(total or 0)

    async def add_activity(self, activity: Activity) -> bool:
        result = await self._session.execute(
            insert(EmployeeActivityRow)
            .values(
                id=activity.id,
                tenant_id=activity.tenant_id,
                kind=activity.kind,
                cycle_id=activity.cycle_id,
                contact_id=activity.contact_id,
                at=activity.at,
                autonomy=activity.autonomy,
                dedupe_key=activity.dedupe_key,
                code=activity.code,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "dedupe_key"])
            .returning(EmployeeActivityRow.id)
        )
        return result.scalar_one_or_none() is not None

    async def activity(
        self, tenant_id: UUID, *, cycle_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[Activity], int]:
        where = [EmployeeActivityRow.tenant_id == tenant_id]
        if cycle_id is not None:
            where.append(EmployeeActivityRow.cycle_id == cycle_id)
        total = await self._session.scalar(
            select(func.count()).select_from(EmployeeActivityRow).where(*where)
        )
        rows = await self._session.scalars(
            select(EmployeeActivityRow)
            .where(*where)
            .order_by(EmployeeActivityRow.at.desc(), EmployeeActivityRow.id)
            .limit(limit)
            .offset(offset)
        )
        return [_activity(r) for r in rows], int(total or 0)

    async def counts(
        self, tenant_id: UUID, since: datetime
    ) -> tuple[dict[str, int], dict[str, int]]:
        cycles = func.count(func.distinct(EmployeeActivityRow.cycle_id))
        kinds = await self._session.execute(
            select(EmployeeActivityRow.kind, cycles)
            .where(EmployeeActivityRow.tenant_id == tenant_id, EmployeeActivityRow.at >= since)
            .group_by(EmployeeActivityRow.kind)
        )
        states = await self._session.execute(
            select(EmployeeAttemptRow.state, func.count())
            .where(
                EmployeeAttemptRow.tenant_id == tenant_id,
                EmployeeAttemptRow.created_at >= since,
            )
            .group_by(EmployeeAttemptRow.state)
        )
        return (
            {str(k): int(n) for k, n in kinds.tuples()},
            {str(s): int(n) for s, n in states.tuples()},
        )

    async def claim(self, claim: OrderClaim) -> UUID:
        await self._session.execute(
            insert(EmployeeOrderClaimRow)
            .values(
                tenant_id=claim.tenant_id,
                key=claim.key,
                cycle_id=claim.cycle_id,
                contact_id=claim.contact_id,
                period=claim.period,
                codes=list(claim.codes),
                created_at=claim.created_at,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "key"])
        )
        holder = await self._session.scalar(
            select(EmployeeOrderClaimRow.cycle_id).where(
                EmployeeOrderClaimRow.tenant_id == claim.tenant_id,
                EmployeeOrderClaimRow.key == claim.key,
            )
        )
        return holder if holder is not None else claim.cycle_id
