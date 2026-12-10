"""Read-only counts over appointments, for the reports `reporting` runs. Nothing here
changes a record. A day is the appointment's own local day, in the time zone it was
booked in."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.scheduling.infrastructure.models import AppointmentRow


class SqlSchedulingReports:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def by_day_and_status(
        self, tenant_id: UUID, start: date, end: date, branch_id: UUID | None = None
    ) -> list[dict[str, Any]]:
        """Appointments by local day and status, for the days from `start` to `end`."""
        where: list[Any] = [
            AppointmentRow.tenant_id == tenant_id,
            AppointmentRow.starts_at >= datetime.combine(start - timedelta(days=1), time(0), UTC),
            AppointmentRow.starts_at < datetime.combine(end + timedelta(days=2), time(0), UTC),
        ]
        if branch_id is not None:
            where.append(AppointmentRow.branch_id == branch_id)
        zone = func.coalesce(func.nullif(AppointmentRow.time_zone, ""), "UTC")
        inner = (
            select(
                func.date(func.timezone(zone, AppointmentRow.starts_at)).label("day"),
                AppointmentRow.status.label("status"),
            )
            .where(*where)
            .subquery()
        )
        rows = await self._session.execute(
            select(inner.c.day, inner.c.status, func.count())
            .where(inner.c.day >= start, inner.c.day <= end)
            .group_by(inner.c.day, inner.c.status)
            .order_by(inner.c.day, inner.c.status)
        )
        return [{"day": day, "status": status, "appointments": int(n)} for day, status, n in rows]
