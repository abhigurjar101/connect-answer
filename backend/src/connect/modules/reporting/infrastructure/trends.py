"""Trend points in the organization's own database (`reporting_trend_points`)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.reporting.application.ports import TrendPoint


class SqlTrendStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def keep(self, tenant_id: UUID, points: Sequence[TrendPoint]) -> None:
        days = sorted({p.day for p in points})
        for day in days:
            await self._session.execute(
                text(
                    "DELETE FROM reporting_trend_points WHERE tenant_id = :t AND day = :d "
                    "AND report_id = ANY(:r)"
                ),
                {"t": tenant_id, "d": day, "r": sorted({p.report_id for p in points})},
            )
        for point in points:
            await self._session.execute(
                text(
                    "INSERT INTO reporting_trend_points (tenant_id, report_id, day, bucket, value)"
                    " VALUES (:t, :r, :d, :b, :v)"
                ),
                {
                    "t": tenant_id,
                    "r": point.report_id,
                    "d": point.day,
                    "b": point.bucket,
                    "v": point.value,
                },
            )

    async def series(self, tenant_id: UUID, report_id: str, since: date) -> list[TrendPoint]:
        found = await self._session.execute(
            text(
                "SELECT report_id, day, bucket, value FROM reporting_trend_points "
                "WHERE tenant_id = :t AND report_id = :r AND day >= :s ORDER BY day, bucket"
            ),
            {"t": tenant_id, "r": report_id, "s": since},
        )
        return [TrendPoint(r.report_id, r.day, r.bucket, int(r.value)) for r in found]
