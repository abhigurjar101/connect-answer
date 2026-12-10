"""The Check Studio's ports in memory, for the tests. Synthetic data only."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from connect.modules.rules.application.check_ports import TypeSettings
from connect.modules.rules.domain.custom import Value
from connect.modules.rules.domain.effective import ConfigLine, OrderScope
from connect.modules.rules.domain.rules import RuleKind
from connect.modules.rules.domain.stages import StageFacts
from connect.modules.rules.domain.studio import CodeChoice, StudioLine, Switches
from connect.platform.audit import AuditRecord


class MemoryStudioStore:
    def __init__(self) -> None:
        self.kept: dict[UUID, Switches] = {}
        self.code_choices: dict[UUID, CodeChoice] = {}
        self.history: list[StudioLine] = []
        self.kept_levels: dict[tuple[UUID, str], str] = {}

    async def levels(self, tenant_id: UUID) -> dict[str, str]:
        return {k: v for (t, k), v in self.kept_levels.items() if t == tenant_id}

    async def save_level(
        self, tenant_id: UUID, key: str, severity: str, by: UUID | None, at: datetime
    ) -> None:
        self.kept_levels[(tenant_id, key)] = severity

    async def switches(self, tenant_id: UUID) -> Switches | None:
        return self.kept.get(tenant_id)

    async def save_switches(self, switches: Switches) -> None:
        self.kept[switches.tenant_id] = switches

    async def choices(
        self, tenant_id: UUID, *, active_only: bool = True
    ) -> builtins.list[CodeChoice]:
        return [
            c
            for c in self.code_choices.values()
            if c.tenant_id == tenant_id and (not active_only or c.state == "active")
        ]

    async def get_choice(self, tenant_id: UUID, choice_id: UUID) -> CodeChoice | None:
        found = self.code_choices.get(choice_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_choice(self, choice: CodeChoice) -> None:
        self.code_choices[choice.id] = choice

    async def add_line(self, line: StudioLine) -> None:
        self.history.append(line)

    async def lines(
        self, tenant_id: UUID, *, check_key: str = "", limit: int = 100
    ) -> builtins.list[StudioLine]:
        found = [
            line
            for line in reversed(self.history)
            if line.tenant_id == tenant_id and (not check_key or line.check_key == check_key)
        ]
        return found[:limit]


class MemoryOrderChecks:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], tuple[tuple[str, str, tuple[str, ...]], ...]] = {}

    async def settings(self, tenant_id: UUID) -> builtins.list[TypeSettings]:
        del tenant_id
        return [TypeSettings(t, s, rows) for (t, s), rows in self.rows.items()]

    async def save(
        self,
        tenant_id: UUID,
        by: UUID,
        order_type: str,
        status: str,
        rows: Sequence[tuple[str, str, Sequence[str]]],
    ) -> None:
        del tenant_id, by
        self.rows[(order_type, status)] = tuple((k, s, tuple(kd)) for k, s, kd in rows)


class MemoryScrub:
    def __init__(self) -> None:
        self.checks: dict[str, str] = {}

    async def settings(self, tenant_id: UUID) -> dict[str, str]:
        del tenant_id
        return dict(self.checks)

    async def save(self, tenant_id: UUID, by: UUID, checks: Mapping[str, str]) -> None:
        del tenant_id, by
        self.checks = dict(checks)


@dataclass
class FakeOrders:
    scopes: dict[UUID, OrderScope] = field(default_factory=dict[UUID, OrderScope])
    facts: dict[UUID, StageFacts] = field(default_factory=dict[UUID, StageFacts])
    lines: dict[UUID, list[ConfigLine]] = field(default_factory=dict[UUID, list[ConfigLine]])
    field_values: dict[UUID, dict[str, Value]] = field(default_factory=dict[UUID, dict[str, Value]])
    stops: dict[UUID, tuple[str, ...]] = field(default_factory=dict[UUID, tuple[str, ...]])
    """What each open order would newly stop on once the lock is on."""

    async def scope(self, tenant_id: UUID, order_id: UUID) -> OrderScope:
        del tenant_id
        return self.scopes[order_id]

    async def stage_facts(self, tenant_id: UUID, order_id: UUID) -> StageFacts:
        del tenant_id
        return self.facts[order_id]

    async def config_lines(self, tenant_id: UUID, order_id: UUID) -> builtins.list[ConfigLine]:
        del tenant_id
        return list(self.lines.get(order_id, []))

    async def values(self, tenant_id: UUID, order_id: UUID) -> dict[str, Value]:
        del tenant_id
        return dict(self.field_values.get(order_id, {}))

    async def open_orders(self, tenant_id: UUID, limit: int) -> builtins.list[UUID]:
        del tenant_id
        return list(self.scopes)[:limit]

    async def newly_blocking(
        self, tenant_id: UUID, order_id: UUID, before: Switches, after: Switches
    ) -> tuple[str, ...]:
        del tenant_id
        if after.mandatory_lock and not before.mandatory_lock:
            return self.stops.get(order_id, ())
        return ()


class FakeQueue:
    def __init__(self) -> None:
        self.raised: list[tuple[UUID, UUID, str, str]] = []

    async def open_fingerprints(self, tenant_id: UUID, order_id: UUID) -> frozenset[str]:
        return frozenset(f for t, o, f, _ in self.raised if (t, o) == (tenant_id, order_id))

    async def raise_conflict(
        self, tenant_id: UUID, order_id: UUID, fingerprint: str, summary: str
    ) -> None:
        self.raised.append((tenant_id, order_id, fingerprint, summary))


class FakeAudit:
    def __init__(self) -> None:
        self.entries: list[AuditRecord] = []

    async def record(self, entry: AuditRecord) -> None:
        self.entries.append(entry)


def _any(body: Mapping[str, Any]) -> Mapping[str, Any]:
    return dict(cast(dict[str, Any], body))


PAYER_CHECKS_KIND = RuleKind(
    owner="orders",
    key="payer_checks",
    label="Order checks for a payer",
    scope_keys=("payer_id", "order_type"),
    validate=_any,
    required=("payer_id",),
)
"""Stands in for orders' kind (rules imports no other module); its validator keeps all."""

CLAIM_SCRUB_KIND = RuleKind(
    owner="billing",
    key="claim_scrub",
    label="Claim scrub for a payer",
    scope_keys=("payer_id",),
    validate=_any,
    required=("payer_id",),
)

QUALIFICATION_KIND = RuleKind(
    owner="intake",
    key="qualification_client",
    label="The client's qualification rules",
    scope_keys=("item_code", "payer_id"),
    validate=_any,
)

SHARE_KIND = RuleKind(
    owner="sample",
    key="share",
    label="Sample share",
    scope_keys=("payer_id", "order_type"),
    validate=_any,
)
"""A kind with two keys of which neither is required: two sets may fit equally."""
