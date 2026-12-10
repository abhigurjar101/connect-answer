"""Read-only counts over resupply cycles, for the reports `reporting` runs. Nothing here
changes a record."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.resupply.infrastructure.models import CycleRow, ProgramRow


class SqlResupplyReports:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def cycles_by_status(
        self, tenant_id: UUID, due_from: date | None = None, due_to: date | None = None
    ) -> list[dict[str, Any]]:
        """Cycles by program and status, for the cycles due in the days."""
        where: list[Any] = [CycleRow.tenant_id == tenant_id]
        if due_from is not None:
            where.append(CycleRow.due_on >= due_from)
        if due_to is not None:
            where.append(CycleRow.due_on <= due_to)
        rows = await self._session.execute(
            select(ProgramRow.name, CycleRow.status, func.count())
            .join(ProgramRow, ProgramRow.id == CycleRow.program_id)
            .where(*where)
            .group_by(ProgramRow.name, CycleRow.status)
            .order_by(ProgramRow.name, CycleRow.status)
        )
        return [{"program": p, "status": s, "cycles": int(n)} for p, s, n in rows]
