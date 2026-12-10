"""What the rule set use cases need from storage. Rules imports no other module: the kinds
come from their owners through the host."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from typing import Protocol
from uuid import UUID

from connect.modules.rules.domain.approval import ApprovalConflict
from connect.modules.rules.domain.rules import HistoryLine, Origin, RuleSet, State


class RuleStore(Protocol):
    async def get(self, tenant_id: UUID, rule_set_id: UUID) -> RuleSet | None: ...

    async def group(
        self, tenant_id: UUID, owner: str, kind: str, scope_key: str, *, lock: bool = False
    ) -> builtins.list[RuleSet]:
        """Every version of one owner's kind and scope, oldest first. With `lock` the rows
        are held until the transaction ends, so two approvals of one scope are made one
        after the other."""
        ...

    async def of_kind(
        self, tenant_id: UUID, owner: str, kind: str, *, states: Sequence[State]
    ) -> builtins.list[RuleSet]:
        """Every version of one owner's kind in these states, every scope."""
        ...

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
        """Newest first, and how many fit in all. A set fits `scope` when it names each of
        those keys with that value."""
        ...

    async def add(self, rule_set: RuleSet) -> None: ...

    async def save(self, rule_set: RuleSet) -> None: ...

    async def add_history(self, line: HistoryLine) -> None: ...

    async def history(self, tenant_id: UUID, rule_set_id: UUID) -> builtins.list[HistoryLine]:
        """Oldest first."""
        ...


class ConflictInbox(Protocol):
    """Where a conflict found when a version is approved goes: a "Needs you" item for the
    organization's rule approver (`rules.approve`), raised once per conflict (wave 3)."""

    async def raise_conflict(
        self, tenant_id: UUID, rule_set: RuleSet, conflict: ApprovalConflict
    ) -> None: ...
