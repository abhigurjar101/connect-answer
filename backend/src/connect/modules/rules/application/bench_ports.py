"""What the rule test bench (GF4) needs from storage and from the modules around it. Rules
imports no other module: the host wires past orders to orders, coverage and Intake, the
policy golden cases to knowledge, and each owner's judge from its own domain."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from connect.modules.rules.domain.bench import BenchCase, BenchRun, CaseFacts
from connect.modules.rules.domain.bench_cases import GoldenCase


class BenchStore(Protocol):
    """Golden cases (changed, switched off, never deleted) and saved runs (only added)."""

    async def cases(self, tenant_id: UUID, *, active_only: bool) -> builtins.list[GoldenCase]:
        """By name."""
        ...

    async def case(self, tenant_id: UUID, case_id: UUID) -> GoldenCase | None: ...

    async def add_case(self, case: GoldenCase) -> None: ...

    async def save_case(self, case: GoldenCase) -> None: ...

    async def add_run(self, run: BenchRun) -> None: ...

    async def runs(self, tenant_id: UUID, limit: int) -> builtins.list[BenchRun]:
        """Newest first, without their rows."""
        ...

    async def run(self, tenant_id: UUID, run_id: UUID) -> BenchRun | None: ...


@dataclass(frozen=True, slots=True)
class PastOrder:
    """One order of the organization as the bench reads it now: in memory only."""

    order_id: UUID
    label: str
    """Its number."""
    facts: CaseFacts


class PastOrders(Protocol):
    """The organization's orders, read only."""

    async def recent(
        self, tenant_id: UUID, *, limit: int, statuses: Sequence[str]
    ) -> builtins.list[UUID]:
        """Newest first; `statuses` empty: every status."""
        ...

    async def read(self, tenant_id: UUID, order_id: UUID) -> PastOrder | None:
        """None: not one of the organization's orders."""
        ...


class CaseFeed(Protocol):
    """Golden cases another module keeps (the knowledge module's policy cases), read only."""

    label: str

    async def cases(self, tenant_id: UUID) -> builtins.list[BenchCase]: ...
