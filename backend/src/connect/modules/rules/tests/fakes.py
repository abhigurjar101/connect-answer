"""Rule sets kept in memory, and a kind to test with. Synthetic data only."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from typing import Any, cast
from uuid import UUID

from connect.modules.rules.domain.rules import HistoryLine, Origin, RuleKind, RuleSet, State
from connect.platform.common.errors import ValidationError


class MemoryRuleStore:
    def __init__(self) -> None:
        self.rows: dict[UUID, RuleSet] = {}
        self.lines: list[HistoryLine] = []
        self.locks: list[str] = []

    async def get(self, tenant_id: UUID, rule_set_id: UUID) -> RuleSet | None:
        found = self.rows.get(rule_set_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def group(
        self, tenant_id: UUID, owner: str, kind: str, scope_key: str, *, lock: bool = False
    ) -> builtins.list[RuleSet]:
        if lock:
            self.locks.append(scope_key)
        return sorted(
            (
                s
                for s in self.rows.values()
                if s.tenant_id == tenant_id
                and (s.owner, s.kind, s.scope_key) == (owner, kind, scope_key)
            ),
            key=lambda s: s.version,
        )

    async def of_kind(
        self, tenant_id: UUID, owner: str, kind: str, *, states: Sequence[State]
    ) -> builtins.list[RuleSet]:
        return sorted(
            (
                s
                for s in self.rows.values()
                if s.tenant_id == tenant_id
                and (s.owner, s.kind) == (owner, kind)
                and s.state in states
            ),
            key=lambda s: (s.scope_key, s.version),
        )

    async def page(
        self,
        tenant_id: UUID,
        *,
        owner: str,
        kind: str,
        state: State | None,
        origin: Origin | None,
        scope: Mapping[str, str],
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[RuleSet], int]:
        found = [
            s
            for s in self.rows.values()
            if s.tenant_id == tenant_id
            and (not owner or s.owner == owner)
            and (not kind or s.kind == kind)
            and (state is None or s.state == state)
            and (origin is None or s.origin == origin)
            and all(s.scope.get(k) == v for k, v in scope.items())
        ]
        found.sort(key=lambda s: s.updated_at, reverse=True)
        return found[offset : offset + limit], len(found)

    def _clash(self, rule_set: RuleSet) -> None:
        for other in self.rows.values():
            if other.id == rule_set.id or other.tenant_id != rule_set.tenant_id:
                continue
            same = (other.owner, other.kind, other.scope_key) == (
                rule_set.owner,
                rule_set.kind,
                rule_set.scope_key,
            )
            if same and other.version == rule_set.version:
                raise AssertionError("two versions with one number")
            if (
                same
                and other.state == rule_set.state == "approved"
                and other.effective_from == rule_set.effective_from
            ):
                raise AssertionError("two approved versions apply from one day")

    async def add(self, rule_set: RuleSet) -> None:
        self._clash(rule_set)
        self.rows[rule_set.id] = rule_set

    async def save(self, rule_set: RuleSet) -> None:
        self._clash(rule_set)
        self.rows[rule_set.id] = rule_set

    async def add_history(self, line: HistoryLine) -> None:
        self.lines.append(line)

    async def history(self, tenant_id: UUID, rule_set_id: UUID) -> builtins.list[HistoryLine]:
        return [
            line
            for line in self.lines
            if line.tenant_id == tenant_id and line.rule_set_id == rule_set_id
        ]


def _limits(body: Mapping[str, Any]) -> Mapping[str, Any]:
    value = body.get("limit")
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValidationError("give the limit as a whole number")
    return {"limit": value, "tags": [str(t) for t in cast(list[Any], body.get("tags") or [])]}


SAMPLE = RuleKind(
    owner="sample",
    key="limits",
    label="Sample limits",
    scope_keys=("item_code", "payer_id", "region"),
    validate=_limits,
    clean_value=lambda key, value: value.upper() if key == "item_code" else value,
)
"""A kind with three scope keys, none required, for the tests."""

PAYER_ONLY = RuleKind(
    owner="sample",
    key="payer_limits",
    label="Sample payer limits",
    scope_keys=("payer_id",),
    validate=_limits,
    required=("payer_id",),
)
