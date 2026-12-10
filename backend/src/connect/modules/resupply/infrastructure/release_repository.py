"""Coverage before a resupply order: the client's choice (`resupply_settings`) and each
cycle's latest check (`resupply_release_checks`), t_0054. No patient detail: the outcome,
the reason in our own words, the payer's id and the id of the check kept by `coverage`."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Text, Uuid, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.resupply.domain.release import (
    CHECK_COVERAGE,
    CheckCoverage,
    CoverageOutcome,
    ReleaseCheck,
    ReleaseOutcome,
    ReleaseSettings,
)
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)
_OUTCOMES: tuple[ReleaseOutcome, ...] = ("released", "held", "overridden")
_COVERAGE: tuple[CoverageOutcome, ...] = (
    "active",
    "inactive",
    "not_found",
    "pending",
    "needs_person",
    "not_connected",
    "failed",
)


class ResupplySettingsRow(Base):
    __tablename__ = "resupply_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    check_coverage: Mapped[str] = mapped_column(Text, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class ResupplyReleaseCheckRow(Base):
    __tablename__ = "resupply_release_checks"

    cycle_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    enrolment_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    checked_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    coverage: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    payer_id: Mapped[str] = mapped_column(Text, nullable=False)
    check_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


def _check(row: ResupplyReleaseCheckRow) -> ReleaseCheck:
    outcome: ReleaseOutcome = "held"
    for known in _OUTCOMES:
        if known == row.outcome:
            outcome = known
    coverage: CoverageOutcome | None = None
    for found in _COVERAGE:
        if found == row.coverage:
            coverage = found
    return ReleaseCheck(
        tenant_id=row.tenant_id,
        cycle_id=row.cycle_id,
        enrolment_id=row.enrolment_id,
        checked_at=row.checked_at,
        outcome=outcome,
        coverage=coverage if coverage is not None else "skipped",
        reason=row.reason,
        payer_id=row.payer_id,
        check_id=row.check_id,
        by=row.by_user,
    )


class SqlReleaseStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def release_settings(self, tenant_id: UUID) -> ReleaseSettings:
        row = await self._session.get(ResupplySettingsRow, tenant_id)
        if row is None:
            return ReleaseSettings(tenant_id=tenant_id)
        choice: CheckCoverage = "default"
        for known in CHECK_COVERAGE:
            if known == row.check_coverage:
                choice = known
        return ReleaseSettings(
            tenant_id=tenant_id,
            check_coverage=choice,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_release_settings(self, settings: ReleaseSettings) -> None:
        row = await self._session.get(ResupplySettingsRow, settings.tenant_id)
        if row is None:
            row = ResupplySettingsRow(tenant_id=settings.tenant_id)
            self._session.add(row)
        row.check_coverage = settings.check_coverage
        row.updated_by = settings.updated_by
        row.updated_at = settings.updated_at
        await self._session.flush()

    async def release_check(self, tenant_id: UUID, cycle_id: UUID) -> ReleaseCheck | None:
        row = await self._session.get(ResupplyReleaseCheckRow, cycle_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return _check(row)

    async def save_release_check(self, check: ReleaseCheck) -> None:
        row = await self._session.get(ResupplyReleaseCheckRow, check.cycle_id)
        if row is None:
            row = ResupplyReleaseCheckRow(cycle_id=check.cycle_id, tenant_id=check.tenant_id)
            self._session.add(row)
        row.enrolment_id = check.enrolment_id
        row.checked_at = check.checked_at
        row.outcome = check.outcome
        row.coverage = check.coverage
        row.reason = check.reason
        row.payer_id = check.payer_id
        row.check_id = check.check_id
        row.by_user = check.by
        await self._session.flush()

    async def last_released_payer(self, tenant_id: UUID, enrolment_id: UUID) -> str:
        found = await self._session.scalar(
            select(ResupplyReleaseCheckRow.payer_id)
            .where(
                ResupplyReleaseCheckRow.tenant_id == tenant_id,
                ResupplyReleaseCheckRow.enrolment_id == enrolment_id,
                ResupplyReleaseCheckRow.outcome.in_(("released", "overridden")),
                ResupplyReleaseCheckRow.payer_id != "",
            )
            .order_by(ResupplyReleaseCheckRow.checked_at.desc())
            .limit(1)
        )
        return found or ""
