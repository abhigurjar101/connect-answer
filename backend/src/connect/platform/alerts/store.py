"""SQL storage for staff alerts. Runs as the staff session kind."""

from datetime import datetime
from typing import cast
from uuid import UUID

from sqlalchemy import DateTime, Text, Uuid, case, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import ColumnElement

from connect.platform.alerts.alerts import Alert, Finding, Severity
from connect.platform.common.ids import new_id
from connect.platform.persistence.base import Base

ALERT_STATES: frozenset[str] = frozenset({"open", "resolved", "all"})


class AlertRow(Base):
    __tablename__ = "staff_alerts"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    rule: Mapped[str] = mapped_column(Text, nullable=False)
    subject_key: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tenant_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    acknowledged_email: Mapped[str] = mapped_column(Text, nullable=False, default="")


def _to_alert(row: AlertRow) -> Alert:
    return Alert(
        id=row.id,
        rule=row.rule,
        key=row.subject_key,
        severity=cast(Severity, row.severity),
        title=row.title,
        detail=row.detail,
        tenant_id=row.tenant_id,
        first_seen_at=row.first_seen_at,
        last_seen_at=row.last_seen_at,
        resolved_at=row.resolved_at,
        acknowledged_at=row.acknowledged_at,
        acknowledged_email=row.acknowledged_email,
    )


def _where(state: str) -> list[ColumnElement[bool]]:
    if state == "open":
        return [AlertRow.resolved_at.is_(None)]
    if state == "resolved":
        return [AlertRow.resolved_at.is_not(None)]
    return []


# Open before resolved, then the most serious, then the newest.
_ORDER = (
    AlertRow.resolved_at.is_not(None),
    case((AlertRow.severity == "critical", 0), (AlertRow.severity == "warning", 1), else_=2),
    AlertRow.last_seen_at.desc(),
    AlertRow.id,
)


class SqlAlertStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def open_keys(self, rule: str) -> set[str]:
        rows = await self._session.scalars(
            select(AlertRow.subject_key).where(
                AlertRow.rule == rule, AlertRow.resolved_at.is_(None)
            )
        )
        return set(rows)

    async def raise_(self, finding: Finding, *, now: datetime) -> None:
        statement = insert(AlertRow).values(
            id=new_id(),
            rule=finding.rule,
            subject_key=finding.key,
            severity=finding.severity,
            title=finding.title,
            detail=finding.detail,
            tenant_id=finding.tenant_id,
            first_seen_at=now,
            last_seen_at=now,
            acknowledged_email="",
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[AlertRow.rule, AlertRow.subject_key],
                index_where=AlertRow.resolved_at.is_(None),
                set_={
                    "last_seen_at": now,
                    "severity": finding.severity,
                    "title": finding.title,
                    "detail": finding.detail,
                },
            )
        )

    async def resolve(self, rule: str, keys: set[str], *, now: datetime) -> None:
        if not keys:
            return
        await self._session.execute(
            update(AlertRow)
            .where(
                AlertRow.rule == rule,
                AlertRow.subject_key.in_(keys),
                AlertRow.resolved_at.is_(None),
            )
            .values(resolved_at=now)
        )

    async def list(self, *, state: str, limit: int, offset: int) -> list[Alert]:
        rows = await self._session.scalars(
            select(AlertRow).where(*_where(state)).order_by(*_ORDER).limit(limit).offset(offset)
        )
        return [_to_alert(row) for row in rows]

    async def count(self, *, state: str) -> int:
        statement = select(func.count()).select_from(AlertRow).where(*_where(state))
        return int(await self._session.scalar(statement) or 0)

    async def open_by_severity(self) -> dict[str, int]:
        rows = await self._session.execute(
            select(AlertRow.severity, func.count())
            .where(AlertRow.resolved_at.is_(None))
            .group_by(AlertRow.severity)
        )
        return {severity: int(count) for severity, count in rows}

    async def get(self, alert_id: UUID) -> Alert | None:
        self._session.expire_all()
        row = await self._session.get(AlertRow, alert_id)
        return None if row is None else _to_alert(row)

    async def acknowledge(self, alert_id: UUID, *, by: UUID, email: str, now: datetime) -> None:
        """Marks an open alert that nobody has acknowledged. Anything else is left alone."""
        await self._session.execute(
            update(AlertRow)
            .where(
                AlertRow.id == alert_id,
                AlertRow.resolved_at.is_(None),
                AlertRow.acknowledged_at.is_(None),
            )
            .values(acknowledged_at=now, acknowledged_by=by, acknowledged_email=email)
        )
