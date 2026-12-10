"""What the Check Studio, the stage map and the effective configuration need from storage
and from the modules around them. Rules imports no other module: the host wires each port
to orders, billing, Intake, delivery and the work queue."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.rules.domain.custom import Value
from connect.modules.rules.domain.effective import ConfigLine, OrderScope
from connect.modules.rules.domain.rules import RuleSet
from connect.modules.rules.domain.runs import (
    CheckRun,
    Pins,
    PolicyCheckResult,
    Reevaluation,
    RunLine,
)
from connect.modules.rules.domain.stages import StageFacts
from connect.modules.rules.domain.studio import CodeChoice, StudioLine, Switches


@dataclass(frozen=True, slots=True)
class TypeSettings:
    """The order checks chosen for an order type (empty: every type) on one status."""

    order_type: str
    status: str
    checks: tuple[tuple[str, str, tuple[str, ...]], ...]
    """(order check, severity, document kinds)."""


class StudioStore(Protocol):
    async def switches(self, tenant_id: UUID) -> Switches | None:
        """The organization's row, or None for an organization made after the change."""
        ...

    async def save_switches(self, switches: Switches) -> None: ...

    async def choices(
        self, tenant_id: UUID, *, active_only: bool = True
    ) -> builtins.list[CodeChoice]: ...

    async def get_choice(self, tenant_id: UUID, choice_id: UUID) -> CodeChoice | None: ...

    async def save_choice(self, choice: CodeChoice) -> None: ...

    async def add_line(self, line: StudioLine) -> None: ...

    async def lines(
        self, tenant_id: UUID, *, check_key: str = "", limit: int = 100
    ) -> builtins.list[StudioLine]:
        """Newest first."""
        ...


class LevelStore(Protocol):
    """The levels the Studio keeps for checks no existing setting holds (t_0096): the
    revenue review checks and "setup missing"."""

    async def levels(self, tenant_id: UUID) -> dict[str, str]:
        """By check key, the levels the organization set. A check not set is left out."""
        ...

    async def save_level(
        self, tenant_id: UUID, key: str, severity: str, by: UUID | None, at: datetime
    ) -> None: ...


class OrderCheckConfig(Protocol):
    """The order check settings `orders` keeps, read and written as its own screen does."""

    async def settings(self, tenant_id: UUID) -> builtins.list[TypeSettings]: ...

    async def save(
        self,
        tenant_id: UUID,
        by: UUID,
        order_type: str,
        status: str,
        rows: Sequence[tuple[str, str, Sequence[str]]],
    ) -> None: ...


class ScrubConfig(Protocol):
    """Billing's scrub settings for every claim: per check, error, warning or off."""

    async def settings(self, tenant_id: UUID) -> dict[str, str]: ...

    async def save(self, tenant_id: UUID, by: UUID, checks: Mapping[str, str]) -> None: ...


class OrderFacts(Protocol):
    """What the stage map and the effective configuration read of one order."""

    async def scope(self, tenant_id: UUID, order_id: UUID) -> OrderScope:
        """The order's type, primary payer, item codes and status. Not found raises."""
        ...

    async def stage_facts(self, tenant_id: UUID, order_id: UUID) -> StageFacts: ...

    async def config_lines(self, tenant_id: UUID, order_id: UUID) -> builtins.list[ConfigLine]:
        """The order checks of the order's next move, from orders' own merge, and the
        claim scrub checks for its payer, from billing's settings and rules."""
        ...

    async def values(self, tenant_id: UUID, order_id: UUID) -> dict[str, Value]:
        """The field values a custom check may read (`custom.FIELDS`). A value not known
        is left out. Never returned to a browser."""
        ...

    async def open_orders(self, tenant_id: UUID, limit: int) -> builtins.list[UUID]:
        """Open and on-hold orders, for a switch's preview."""
        ...

    async def newly_blocking(
        self, tenant_id: UUID, order_id: UUID, before: Switches, after: Switches
    ) -> tuple[str, ...]:
        """The order checks that would stop the order's completion with `after` and do not
        with `before`. Reads only."""
        ...


class ConflictQueue(Protocol):
    """Conflicts are 'Needs you' items on the order in the work queue, for the
    organization's rule approver."""

    async def open_fingerprints(self, tenant_id: UUID, order_id: UUID) -> frozenset[str]: ...

    async def raise_conflict(
        self, tenant_id: UUID, order_id: UUID, fingerprint: str, summary: str
    ) -> None: ...


class RunStore(Protocol):
    """Check runs and re-evaluations (t_0104). Runs are only ever added."""

    async def add_run(self, run: CheckRun) -> None: ...

    async def runs(
        self,
        tenant_id: UUID,
        *,
        order_id: UUID | None = None,
        since: datetime | None = None,
        limit: int = 100,
    ) -> builtins.list[CheckRun]:
        """Newest first."""
        ...

    async def add_reevaluation(self, job: Reevaluation) -> None: ...

    async def save_reevaluation(self, job: Reevaluation) -> None: ...

    async def reevaluation(self, tenant_id: UUID, job_id: UUID) -> Reevaluation | None: ...

    async def reevaluations(self, tenant_id: UUID, limit: int = 50) -> builtins.list[Reevaluation]:
        """Newest first."""
        ...


class OrderChecking(Protocol):
    """What a check run reads of an order, wired by the host to orders, billing and
    coverage (wave 3). Reads only."""

    async def lines(self, tenant_id: UUID, order_id: UUID) -> builtins.list[RunLine]:
        """Every order check of the order's next move as orders runs it, and the custom
        checks that apply, each with the shared result."""
        ...

    async def pins(self, tenant_id: UUID, order_id: UUID) -> Pins:
        """The versions that apply to the order now: rule sets, settings, fee schedule and
        contract, claim route."""
        ...

    async def preview_lines(self, tenant_id: UUID, scope: OrderScope) -> builtins.list[ConfigLine]:
        """What orders' merge and billing's settings choose for a scope with no order yet
        (an order type, a payer, item codes), on completing the order."""
        ...


class PolicyEvaluator(Protocol):
    """Approved policy checks judged on an order, by the knowledge module's own rules
    (wave 3). Reads only."""

    async def evaluate(
        self, tenant_id: UUID, order_id: UUID, sets: Sequence[RuleSet]
    ) -> builtins.list[PolicyCheckResult]: ...


class FailureQueue(Protocol):
    """A custom check that fails on an event or a schedule and asks to escalate raises a
    "Needs you" item on the order, once (wave 3)."""

    async def open_fingerprints(self, tenant_id: UUID, order_id: UUID) -> frozenset[str]: ...

    async def raise_failure(
        self, tenant_id: UUID, order_id: UUID, fingerprint: str, summary: str
    ) -> None: ...
