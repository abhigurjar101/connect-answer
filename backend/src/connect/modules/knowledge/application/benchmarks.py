"""The operational benchmark dataset: its metrics and, per organization, the values kept so
far (none until Intelligence computes them)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol
from uuid import UUID, uuid4

from connect.modules.knowledge.domain.benchmarks import (
    METRICS,
    BenchmarkValue,
    Metric,
    check_value,
)
from connect.platform.common.time import utcnow


class BenchmarkStore(Protocol):
    async def latest(self, tenant_id: UUID) -> list[BenchmarkValue]:
        """The newest value of each metric."""
        ...

    async def add(self, value: BenchmarkValue) -> None: ...


@dataclass(frozen=True, slots=True)
class BenchmarkRow:
    metric: Metric
    latest: BenchmarkValue | None


class BenchmarkService:
    def __init__(
        self,
        store: BenchmarkStore,
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._now = now
        self._new_id = new_id

    async def table(self, tenant_id: UUID) -> list[BenchmarkRow]:
        latest = {v.metric: v for v in await self._store.latest(tenant_id)}
        return [BenchmarkRow(m, latest.get(m.key)) for m in METRICS]

    async def record(
        self,
        tenant_id: UUID,
        metric: str,
        *,
        period_start: date,
        period_end: date,
        value: float,
        sample_size: int,
        by: str,
    ) -> BenchmarkValue:
        """Kept by whatever computes it (Intelligence), never typed in by hand."""
        made = check_value(
            BenchmarkValue(
                id=self._new_id(),
                tenant_id=tenant_id,
                metric=metric,
                period_start=period_start,
                period_end=period_end,
                value=float(value),
                sample_size=int(sample_size),
                computed_at=self._now(),
                computed_by=by[:200],
            )
        )
        await self._store.add(made)
        return made
