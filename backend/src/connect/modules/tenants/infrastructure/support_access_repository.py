"""SQL storage for time-limited support access, in the control plane. Row-level security
decides who sees and writes what (migration cp_0012): the caller sets the session's
principal first, as staff or as one organization's person."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Integer, Text, Uuid, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.tenants.domain.support_access import (
    REQUEST_LIFETIME,
    Event,
    Grant,
    GrantState,
    Preapproval,
)
from connect.platform.persistence.base import Base


class PreapprovalRow(Base):
    __tablename__ = "support_access_preapprovals"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    max_hours: Mapped[int] = mapped_column(Integer, nullable=False)
    staff_email: Mapped[str] = mapped_column(Text, nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_by: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    created_email: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class GrantRow(Base):
    __tablename__ = "support_access_grants"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    staff_user_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    staff_email: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    hours: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    preapproval_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    decided_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    decided_email: Mapped[str] = mapped_column(Text, nullable=False, default="")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_by_email: Mapped[str] = mapped_column(Text, nullable=False, default="")


class EventRow(Base):
    __tablename__ = "support_access_events"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    grant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actor_kind: Mapped[str] = mapped_column(Text, nullable=False)
    actor_email: Mapped[str] = mapped_column(Text, nullable=False, default="")
    action: Mapped[str] = mapped_column(Text, nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")


_STATES: tuple[GrantState, ...] = (
    "requested",
    "approved",
    "denied",
    "cancelled",
    "revoked",
    "expired",
)


def _state(value: str) -> GrantState:
    for known in _STATES:
        if value == known:
            return known
    raise ValueError(f"unknown support access state {value!r}")


def _grant(row: GrantRow) -> Grant:
    return Grant(
        id=row.id,
        tenant_id=row.tenant_id,
        staff_user_id=row.staff_user_id,
        staff_email=row.staff_email,
        reason=row.reason,
        hours=row.hours,
        state=_state(row.state),
        requested_at=row.requested_at,
        preapproval_id=row.preapproval_id,
        decided_by=row.decided_by,
        decided_email=row.decided_email,
        decided_at=row.decided_at,
        decision_note=row.decision_note,
        starts_at=row.starts_at,
        expires_at=row.expires_at,
        ended_at=row.ended_at,
        ended_by_email=row.ended_by_email,
    )


def _preapproval(row: PreapprovalRow) -> Preapproval:
    return Preapproval(
        id=row.id,
        tenant_id=row.tenant_id,
        max_hours=row.max_hours,
        staff_email=row.staff_email,
        note=row.note,
        valid_until=row.valid_until,
        created_by=row.created_by,
        created_email=row.created_email,
        created_at=row.created_at,
        revoked_by=row.revoked_by,
        revoked_at=row.revoked_at,
    )


def _grant_values(grant: Grant) -> dict[str, object]:
    return {
        "state": grant.state,
        "decided_by": grant.decided_by,
        "decided_email": grant.decided_email,
        "decided_at": grant.decided_at,
        "decision_note": grant.decision_note,
        "starts_at": grant.starts_at,
        "expires_at": grant.expires_at,
        "ended_at": grant.ended_at,
        "ended_by_email": grant.ended_by_email,
    }


class SqlSupportAccessStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_grant(self, grant: Grant) -> None:
        self._session.add(
            GrantRow(
                id=grant.id,
                tenant_id=grant.tenant_id,
                staff_user_id=grant.staff_user_id,
                staff_email=grant.staff_email,
                reason=grant.reason,
                hours=grant.hours,
                requested_at=grant.requested_at,
                preapproval_id=grant.preapproval_id,
                **_grant_values(grant),
            )
        )
        await self._session.flush()

    async def save_grant(self, grant: Grant) -> None:
        await self._session.execute(
            update(GrantRow).where(GrantRow.id == grant.id).values(**_grant_values(grant))
        )
        self._session.expire_all()

    async def grant(self, grant_id: UUID) -> Grant | None:
        row = await self._session.scalar(
            select(GrantRow)
            .where(GrantRow.id == grant_id)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _grant(row)

    async def grants(
        self,
        *,
        tenant_id: UUID | None,
        staff_user_id: UUID | None = None,
        states: tuple[GrantState, ...] = (),
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[Grant], int]:
        filters = []
        if tenant_id is not None:
            filters.append(GrantRow.tenant_id == tenant_id)
        if staff_user_id is not None:
            filters.append(GrantRow.staff_user_id == staff_user_id)
        if states:
            filters.append(GrantRow.state.in_(states))
        rows = await self._session.scalars(
            select(GrantRow)
            .where(*filters)
            .order_by(GrantRow.requested_at.desc(), GrantRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        total = await self._session.scalar(
            select(func.count()).select_from(GrantRow).where(*filters)
        )
        return [_grant(row) for row in rows], int(total or 0)

    async def due(self, now: datetime, *, tenant_id: UUID | None) -> list[Grant]:
        statement = select(GrantRow).where(
            or_(
                (GrantRow.state == "approved") & (GrantRow.expires_at <= now),
                (GrantRow.state == "requested") & (GrantRow.requested_at <= now - REQUEST_LIFETIME),
            )
        )
        if tenant_id is not None:
            statement = statement.where(GrantRow.tenant_id == tenant_id)
        rows = await self._session.scalars(
            statement.limit(500).execution_options(populate_existing=True)
        )
        return [_grant(row) for row in rows]

    async def add_preapproval(self, preapproval: Preapproval) -> None:
        self._session.add(
            PreapprovalRow(
                id=preapproval.id,
                tenant_id=preapproval.tenant_id,
                max_hours=preapproval.max_hours,
                staff_email=preapproval.staff_email,
                note=preapproval.note,
                valid_until=preapproval.valid_until,
                created_by=preapproval.created_by,
                created_email=preapproval.created_email,
                created_at=preapproval.created_at,
                revoked_by=preapproval.revoked_by,
                revoked_at=preapproval.revoked_at,
            )
        )
        await self._session.flush()

    async def save_preapproval(self, preapproval: Preapproval) -> None:
        await self._session.execute(
            update(PreapprovalRow)
            .where(PreapprovalRow.id == preapproval.id)
            .values(revoked_by=preapproval.revoked_by, revoked_at=preapproval.revoked_at)
        )
        self._session.expire_all()

    async def preapproval(self, preapproval_id: UUID) -> Preapproval | None:
        row = await self._session.scalar(
            select(PreapprovalRow)
            .where(PreapprovalRow.id == preapproval_id)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _preapproval(row)

    async def preapprovals(self, tenant_id: UUID) -> list[Preapproval]:
        rows = await self._session.scalars(
            select(PreapprovalRow)
            .where(PreapprovalRow.tenant_id == tenant_id)
            .order_by(PreapprovalRow.created_at.desc(), PreapprovalRow.id)
            .limit(200)
            .execution_options(populate_existing=True)
        )
        return [_preapproval(row) for row in rows]

    async def add_event(self, event: Event) -> None:
        self._session.add(
            EventRow(
                id=event.id,
                grant_id=event.grant_id,
                tenant_id=event.tenant_id,
                at=event.at,
                actor_kind=event.actor_kind,
                actor_email=event.actor_email,
                action=event.action,
                detail=event.detail,
            )
        )
        await self._session.flush()

    async def events(self, grant_id: UUID) -> list[Event]:
        rows = await self._session.scalars(
            select(EventRow)
            .where(EventRow.grant_id == grant_id)
            .order_by(EventRow.at, EventRow.id)
            .limit(1000)
        )
        return [
            Event(
                id=row.id,
                grant_id=row.grant_id,
                tenant_id=row.tenant_id,
                at=row.at,
                actor_kind="staff"
                if row.actor_kind == "staff"
                else "client"
                if row.actor_kind == "client"
                else "system",
                actor_email=row.actor_email,
                action=row.action,
                detail=row.detail,
            )
            for row in rows
        ]
