"""Payer and plan master data in the tenant's database (t_0107): history, administrators and
networks, and the ids other systems know a record by."""

from __future__ import annotations

import builtins
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Text, Uuid, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.coverage.domain.master import (
    EntityKind,
    FieldChange,
    HistoryAction,
    HistoryLine,
    MappedKind,
    PlanParty,
    SourceId,
    mapped_kind_of,
    party_kind_of,
)
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class CoverageHistoryRow(Base):
    __tablename__ = "coverage_master_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    entity_kind: Mapped[str] = mapped_column(Text, nullable=False)
    entity_key: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    changes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")


class CoveragePartyRow(Base):
    __tablename__ = "coverage_plan_parties"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    phone: Mapped[str] = mapped_column(Text, nullable=False, default="")
    website: Mapped[str] = mapped_column(Text, nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="person")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class CoverageSourceIdRow(Base):
    __tablename__ = "coverage_source_ids"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    entity_kind: Mapped[str] = mapped_column(Text, nullable=False)
    entity_key: Mapped[str] = mapped_column(Text, nullable=False)
    system: Mapped[str] = mapped_column(Text, nullable=False)
    source_id: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


_ENTITY_KINDS: dict[str, EntityKind] = {
    "payer": "payer",
    "plan": "plan",
    "administrator": "administrator",
    "network": "network",
    "source_id": "source_id",
}
_ACTIONS: dict[str, HistoryAction] = {
    "added": "added",
    "changed": "changed",
    "deactivated": "deactivated",
    "reactivated": "reactivated",
    "ended": "ended",
    "list_saved": "list_saved",
    "removed": "removed",
}


def _line(row: CoverageHistoryRow) -> HistoryLine:
    return HistoryLine(
        id=row.id,
        tenant_id=row.tenant_id,
        entity_kind=_ENTITY_KINDS[row.entity_kind],
        entity_key=row.entity_key,
        at=row.at,
        by=row.by_user,
        action=_ACTIONS[row.action],
        changes=tuple(
            FieldChange(str(c.get("field", "")), str(c.get("before", "")), str(c.get("after", "")))
            for c in row.changes or []
        ),
        note=row.note,
    )


class SqlHistoryStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, line: HistoryLine) -> None:
        self._session.add(
            CoverageHistoryRow(
                id=line.id,
                tenant_id=line.tenant_id,
                entity_kind=line.entity_kind,
                entity_key=line.entity_key,
                at=line.at,
                by_user=line.by,
                action=line.action,
                changes=[
                    {"field": c.field, "before": c.before, "after": c.after} for c in line.changes
                ],
                note=line.note,
            )
        )
        await self._session.flush()

    async def of(
        self, tenant_id: UUID, entity_kind: EntityKind, entity_key: str, *, limit: int
    ) -> builtins.list[HistoryLine]:
        rows = await self._session.scalars(
            select(CoverageHistoryRow)
            .where(
                CoverageHistoryRow.tenant_id == tenant_id,
                CoverageHistoryRow.entity_kind == entity_kind,
                CoverageHistoryRow.entity_key == entity_key,
            )
            .order_by(CoverageHistoryRow.at.desc(), CoverageHistoryRow.id)
            .limit(limit)
        )
        return [_line(row) for row in rows]


def _party(row: CoveragePartyRow) -> PlanParty:
    return PlanParty(
        id=row.id,
        tenant_id=row.tenant_id,
        kind=party_kind_of(row.kind),
        name=row.name,
        created_at=row.created_at,
        updated_at=row.updated_at,
        code=row.code,
        phone=row.phone,
        website=row.website,
        notes=row.notes,
        active=row.active,
        source="legacy" if row.source == "legacy" else "person",
        created_by=row.created_by,
        updated_by=row.updated_by,
    )


def _fill_party(row: CoveragePartyRow, party: PlanParty) -> None:
    row.name = party.name
    row.code = party.code
    row.phone = party.phone
    row.website = party.website
    row.notes = party.notes
    row.active = party.active
    row.updated_at = party.updated_at
    row.updated_by = party.updated_by


class SqlPartyStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def all(self, tenant_id: UUID) -> builtins.list[PlanParty]:
        rows = await self._session.scalars(
            select(CoveragePartyRow).where(CoveragePartyRow.tenant_id == tenant_id)
        )
        return [_party(row) for row in rows]

    async def get(self, tenant_id: UUID, party_id: UUID) -> PlanParty | None:
        row = await self._session.get(CoveragePartyRow, party_id)
        return _party(row) if row is not None and row.tenant_id == tenant_id else None

    async def add(self, party: PlanParty) -> None:
        row = CoveragePartyRow(
            id=party.id,
            tenant_id=party.tenant_id,
            kind=party.kind,
            source=party.source,
            created_at=party.created_at,
            created_by=party.created_by,
        )
        _fill_party(row, party)
        self._session.add(row)
        await self._session.flush()

    async def save(self, party: PlanParty) -> None:
        row = await self._session.get(CoveragePartyRow, party.id)
        if row is None or row.tenant_id != party.tenant_id:
            return
        _fill_party(row, party)
        await self._session.flush()


def _source_id(row: CoverageSourceIdRow) -> SourceId:
    return SourceId(
        id=row.id,
        tenant_id=row.tenant_id,
        entity_kind=mapped_kind_of(row.entity_kind),
        entity_key=row.entity_key,
        system=row.system,
        source_id=row.source_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
        note=row.note,
        active=row.active,
        created_by=row.created_by,
        updated_by=row.updated_by,
    )


class SqlSourceIdStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def of_entity(
        self, tenant_id: UUID, entity_kind: MappedKind, entity_key: str
    ) -> builtins.list[SourceId]:
        rows = await self._session.scalars(
            select(CoverageSourceIdRow).where(
                CoverageSourceIdRow.tenant_id == tenant_id,
                CoverageSourceIdRow.entity_kind == entity_kind,
                CoverageSourceIdRow.entity_key == entity_key,
            )
        )
        return [_source_id(row) for row in rows]

    async def matching(
        self, tenant_id: UUID, entity_kind: MappedKind, system: str, source_id: str
    ) -> builtins.list[SourceId]:
        rows = await self._session.scalars(
            select(CoverageSourceIdRow).where(
                CoverageSourceIdRow.tenant_id == tenant_id,
                CoverageSourceIdRow.entity_kind == entity_kind,
                CoverageSourceIdRow.system == system,
                CoverageSourceIdRow.source_id == source_id,
            )
        )
        return [_source_id(row) for row in rows]

    async def of_tenant(self, tenant_id: UUID, entity_kind: MappedKind) -> builtins.list[SourceId]:
        rows = await self._session.scalars(
            select(CoverageSourceIdRow).where(
                CoverageSourceIdRow.tenant_id == tenant_id,
                CoverageSourceIdRow.entity_kind == entity_kind,
                CoverageSourceIdRow.active.is_(True),
            )
        )
        return [_source_id(row) for row in rows]

    async def get(self, tenant_id: UUID, item_id: UUID) -> SourceId | None:
        row = await self._session.get(CoverageSourceIdRow, item_id)
        return _source_id(row) if row is not None and row.tenant_id == tenant_id else None

    async def add(self, item: SourceId) -> None:
        self._session.add(
            CoverageSourceIdRow(
                id=item.id,
                tenant_id=item.tenant_id,
                entity_kind=item.entity_kind,
                entity_key=item.entity_key,
                system=item.system,
                source_id=item.source_id,
                note=item.note,
                active=item.active,
                created_at=item.created_at,
                created_by=item.created_by,
                updated_at=item.updated_at,
                updated_by=item.updated_by,
            )
        )
        await self._session.flush()

    async def save(self, item: SourceId) -> None:
        row = await self._session.get(CoverageSourceIdRow, item.id)
        if row is None or row.tenant_id != item.tenant_id:
            return
        row.note = item.note
        row.active = item.active
        row.updated_at = item.updated_at
        row.updated_by = item.updated_by
        await self._session.flush()
