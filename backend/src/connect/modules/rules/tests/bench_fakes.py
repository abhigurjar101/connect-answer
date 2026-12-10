"""The rule test bench's storage and past orders kept in memory. Synthetic data only."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import replace
from uuid import UUID

from connect.modules.rules.application.bench_ports import PastOrder
from connect.modules.rules.domain.bench import BenchCase, BenchRun
from connect.modules.rules.domain.bench_cases import GoldenCase


class MemoryBenchStore:
    def __init__(self) -> None:
        self.golden: dict[UUID, GoldenCase] = {}
        self.kept: list[BenchRun] = []
        self.writes = 0

    async def cases(self, tenant_id: UUID, *, active_only: bool) -> builtins.list[GoldenCase]:
        return sorted(
            (
                c
                for c in self.golden.values()
                if c.tenant_id == tenant_id and (c.active or not active_only)
            ),
            key=lambda c: c.name,
        )

    async def case(self, tenant_id: UUID, case_id: UUID) -> GoldenCase | None:
        found = self.golden.get(case_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def add_case(self, case: GoldenCase) -> None:
        self.writes += 1
        self.golden[case.id] = case

    async def save_case(self, case: GoldenCase) -> None:
        self.writes += 1
        self.golden[case.id] = case

    async def add_run(self, run: BenchRun) -> None:
        self.writes += 1
        self.kept.append(run)

    async def runs(self, tenant_id: UUID, limit: int) -> builtins.list[BenchRun]:
        found = [replace(r, rows=()) for r in self.kept if r.tenant_id == tenant_id]
        return list(reversed(found))[:limit]

    async def run(self, tenant_id: UUID, run_id: UUID) -> BenchRun | None:
        return next((r for r in self.kept if r.tenant_id == tenant_id and r.id == run_id), None)


class MemoryPastOrders:
    def __init__(self) -> None:
        self.orders: dict[UUID, tuple[UUID, PastOrder, str]] = {}
        """By order id: the tenant, the order and its status."""

    def add(self, tenant_id: UUID, order: PastOrder, status: str = "done") -> None:
        self.orders[order.order_id] = (tenant_id, order, status)

    async def recent(
        self, tenant_id: UUID, *, limit: int, statuses: Sequence[str]
    ) -> builtins.list[UUID]:
        return [
            order_id
            for order_id, (tenant, _, status) in self.orders.items()
            if tenant == tenant_id and (not statuses or status in statuses)
        ][:limit]

    async def read(self, tenant_id: UUID, order_id: UUID) -> PastOrder | None:
        found = self.orders.get(order_id)
        return found[1] if found is not None and found[0] == tenant_id else None


class MemoryFeed:
    label = "Fed cases"

    def __init__(self, cases: dict[UUID, list[BenchCase]]) -> None:
        self._cases = cases

    async def cases(self, tenant_id: UUID) -> builtins.list[BenchCase]:
        return list(self._cases.get(tenant_id, []))
