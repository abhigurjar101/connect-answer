"""A payer's plans and groups in the tenant's database (t_0095)."""

from __future__ import annotations

import builtins
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import Boolean, Date, DateTime, Text, Uuid, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.coverage.domain.plans import PayerPlan, plan_kind_of
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class CoveragePlanRow(Base):
    __tablename__ = "coverage_payer_plans"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    payer_id: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    plan_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    plan_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    administrator: Mapped[str] = mapped_column(Text, nullable=False, default="")
    employer: Mapped[str] = mapped_column(Text, nullable=False, default="")
    network: Mapped[str] = mapped_column(Text, nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="person")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    administrator_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    network_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    payer_class: Mapped[str] = mapped_column(Text, nullable=False, default="")
    """The plan's own class (t_0111, GF1). Empty: its payer's."""


def _plan(row: CoveragePlanRow) -> PayerPlan:
    return PayerPlan(
        id=row.id,
        tenant_id=row.tenant_id,
        payer_id=row.payer_id,
        kind=plan_kind_of(row.kind),
        code=row.code,
        created_at=row.created_at,
        updated_at=row.updated_at,
        name=row.name,
        plan_id=row.plan_id,
        plan_type=row.plan_type,
        administrator=row.administrator,
        employer=row.employer,
        network=row.network,
        notes=row.notes,
        active=row.active,
        source="legacy" if row.source == "legacy" else "person",
        created_by=row.created_by,
        updated_by=row.updated_by,
        end_date=row.end_date,
        administrator_id=row.administrator_id,
        network_id=row.network_id,
        payer_class=row.payer_class or "",
    )


def _fill(row: CoveragePlanRow, plan: PayerPlan) -> None:
    row.code = plan.code
    row.name = plan.name
    row.plan_id = plan.plan_id
    row.plan_type = plan.plan_type
    row.administrator = plan.administrator
    row.employer = plan.employer
    row.network = plan.network
    row.notes = plan.notes
    row.active = plan.active
    row.updated_at = plan.updated_at
    row.updated_by = plan.updated_by
    row.end_date = plan.end_date
    row.administrator_id = plan.administrator_id
    row.network_id = plan.network_id
    row.payer_class = plan.payer_class


class SqlPlanStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def of_payer(self, tenant_id: UUID, payer_id: str) -> builtins.list[PayerPlan]:
        rows = await self._session.scalars(
            select(CoveragePlanRow).where(
                CoveragePlanRow.tenant_id == tenant_id, CoveragePlanRow.payer_id == payer_id
            )
        )
        return [_plan(row) for row in rows]

    async def of_tenant(self, tenant_id: UUID) -> builtins.list[PayerPlan]:
        rows = await self._session.scalars(
            select(CoveragePlanRow).where(CoveragePlanRow.tenant_id == tenant_id)
        )
        return [_plan(row) for row in rows]

    async def get(self, tenant_id: UUID, plan_id: UUID) -> PayerPlan | None:
        row = await self._session.get(CoveragePlanRow, plan_id)
        return _plan(row) if row is not None and row.tenant_id == tenant_id else None

    async def add(self, plan: PayerPlan) -> None:
        row = CoveragePlanRow(
            id=plan.id,
            tenant_id=plan.tenant_id,
            payer_id=plan.payer_id,
            kind=plan.kind,
            source=plan.source,
            created_at=plan.created_at,
            created_by=plan.created_by,
        )
        _fill(row, plan)
        self._session.add(row)
        await self._session.flush()

    async def save(self, plan: PayerPlan) -> None:
        row = await self._session.get(CoveragePlanRow, plan.id)
        if row is None or row.tenant_id != plan.tenant_id:
            return
        _fill(row, plan)
        await self._session.flush()
