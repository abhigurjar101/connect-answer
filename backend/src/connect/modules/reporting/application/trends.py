"""Trends: each counter report's buckets kept once a day, so a person can see how the
numbers moved. The scheduler keeps the points; a person sees a report's series only
when they may run that report. Only bucket names and counts are kept, never a row.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID

from connect.modules.reporting.application.ports import TrendPoint, TrendStore
from connect.modules.reporting.application.service import ReportingService, Viewer
from connect.platform.common.errors import ValidationError
from connect.platform.common.time import utcnow

MAX_DAYS = 366
MAX_BUCKETS = 12


@dataclass(frozen=True, slots=True)
class TrendSeries:
    report_id: str
    title: str
    days: list[date]
    buckets: list[str]
    values: dict[str, list[int]]
    """Per bucket, one number per day (0 on a day it was not kept)."""


class ReportingTrends:
    def __init__(
        self,
        reporting: ReportingService,
        store: TrendStore,
        *,
        today: Callable[[], date] | None = None,
    ) -> None:
        self._reporting = reporting
        self._store = store
        self._today = today or (lambda: utcnow().date())

    async def keep_today(self, tenant_id: UUID) -> int:
        """The scheduler's daily pass for one organization. A counter that fails (for
        example one that needs a parameter) is skipped; the rest are kept."""
        day = self._today()
        points: list[TrendPoint] = []
        for report in self._reporting.counters():
            if any(p.required for p in report.params):
                continue
            for bucket, value in (await self._reporting.counts_now(tenant_id, report.id))[
                :MAX_BUCKETS
            ]:
                points.append(TrendPoint(report.id, day, bucket[:120], value))
        await self._store.keep(tenant_id, points)
        return len(points)

    async def series(
        self, tenant_id: UUID, viewer: Viewer, report_id: str, days: int = 30
    ) -> TrendSeries:
        if not 1 <= days <= MAX_DAYS:
            raise ValidationError(f"choose between 1 and {MAX_DAYS} days")
        report = self._reporting.report(viewer, report_id)
        if report.counter is None:
            raise ValidationError(f"{report.title} is not a counter")
        today = self._today()
        since = today - timedelta(days=days - 1)
        points = await self._store.series(tenant_id, report.id, since)
        span = [since + timedelta(days=n) for n in range(days)]
        totals: dict[str, int] = {}
        for point in points:
            totals[point.bucket] = totals.get(point.bucket, 0) + point.value
        buckets = sorted(totals, key=lambda b: (-totals[b], b))[:MAX_BUCKETS]
        values = {bucket: [0] * days for bucket in buckets}
        for point in points:
            if point.bucket in values:
                values[point.bucket][(point.day - since).days] = point.value
        return TrendSeries(report.id, report.title, span, buckets, values)
