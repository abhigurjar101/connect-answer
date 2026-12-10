"""Benchmark values in the organization's database (`t_0107`)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.knowledge.domain.benchmarks import BenchmarkValue

_COLUMNS = (
    "id, tenant_id, metric, period_start, period_end, value, sample_size, computed_at, computed_by"
)


class SqlBenchmarkStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def latest(self, tenant_id: UUID) -> list[BenchmarkValue]:
        rows = await self._session.execute(
            text(
                f"SELECT DISTINCT ON (metric) {_COLUMNS} FROM public.knowledge_benchmarks"
                " WHERE tenant_id = :tenant ORDER BY metric, period_end DESC, computed_at DESC"
            ),
            {"tenant": tenant_id},
        )
        return [
            BenchmarkValue(
                id=r.id,
                tenant_id=r.tenant_id,
                metric=r.metric,
                period_start=r.period_start,
                period_end=r.period_end,
                value=float(r.value),
                sample_size=int(r.sample_size),
                computed_at=r.computed_at,
                computed_by=r.computed_by,
            )
            for r in rows
        ]

    async def add(self, value: BenchmarkValue) -> None:
        await self._session.execute(
            text(
                f"INSERT INTO public.knowledge_benchmarks ({_COLUMNS}) VALUES (:id, :tenant,"
                " :metric, :start, :end, :value, :n, :at, :by)"
            ),
            {
                "id": value.id,
                "tenant": value.tenant_id,
                "metric": value.metric,
                "start": value.period_start,
                "end": value.period_end,
                "value": value.value,
                "n": value.sample_size,
                "at": value.computed_at,
                "by": value.computed_by,
            },
        )
