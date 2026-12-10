"""A learning store kept in memory, for tests."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from uuid import UUID

from connect.modules.intake.domain.quality import (
    CheckCount,
    FieldCheck,
    LearningItem,
    LearningKind,
    LearningState,
    check_counts,
)


@dataclass
class MemoryLearning:
    field_checks: list[FieldCheck] = field(default_factory=list[FieldCheck])
    kept: list[LearningItem] = field(default_factory=list[LearningItem])

    async def add_checks(self, checks: Sequence[FieldCheck]) -> None:
        self.field_checks.extend(checks)

    async def checks(
        self, tenant_id: UUID, *, since: datetime, until: datetime, opened: bool = True
    ) -> builtins.list[FieldCheck]:
        found = sorted(
            (c for c in self.field_checks if c.tenant_id == tenant_id and since <= c.at < until),
            key=lambda c: c.at,
        )
        return found if opened else [replace(c, before=(), after=(), label="") for c in found]

    async def check_counts(
        self, tenant_id: UUID, *, since: datetime, until: datetime
    ) -> builtins.list[CheckCount]:
        return list(check_counts(await self.checks(tenant_id, since=since, until=until)))

    async def add_item(self, item: LearningItem) -> None:
        self.kept.append(item)

    async def save_item(self, item: LearningItem) -> None:
        self.kept = [item if kept.id == item.id else kept for kept in self.kept]

    async def get_item(self, tenant_id: UUID, item_id: UUID) -> LearningItem | None:
        return next((i for i in self.kept if i.id == item_id and i.tenant_id == tenant_id), None)

    async def item_by_key(
        self, tenant_id: UUID, kind: LearningKind, key: str
    ) -> LearningItem | None:
        found = [
            i for i in self.kept if i.tenant_id == tenant_id and i.kind == kind and i.key == key
        ]
        return found[-1] if found else None

    async def items(
        self,
        tenant_id: UUID,
        kind: LearningKind,
        *,
        state: LearningState | None = None,
        limit: int = 500,
    ) -> builtins.list[LearningItem]:
        found = [
            i
            for i in reversed(self.kept)
            if i.tenant_id == tenant_id and i.kind == kind and (state is None or i.state == state)
        ]
        return found[:limit]
