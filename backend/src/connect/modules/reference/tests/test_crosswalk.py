"""The billing code crosswalk (t_0095): code history by date of service, the "code changed
for this date" warning, and overlapping rows refused. Invented codes and dates only."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.reference.application.crosswalk import Crosswalk
from connect.modules.reference.domain.crosswalk import CodeChange, code_on
from connect.platform.common.errors import ValidationError

TENANT = uuid4()
USER = uuid4()
NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)


class MemoryCrosswalkStore:
    def __init__(self) -> None:
        self.kept: dict[UUID, CodeChange] = {}

    async def changes(
        self, tenant_id: UUID, *, codes: Sequence[str] = ()
    ) -> builtins.list[CodeChange]:
        return [
            c
            for c in self.kept.values()
            if c.tenant_id == tenant_id
            and (not codes or c.old_code in codes or c.new_code in codes)
        ]

    async def get(self, tenant_id: UUID, change_id: UUID) -> CodeChange | None:
        return self.kept.get(change_id)

    async def add(self, change: CodeChange) -> None:
        self.kept[change.id] = change

    async def save(self, change: CodeChange) -> None:
        self.kept[change.id] = change


def change(old: str, new: str, start: date, end: date | None = None) -> CodeChange:
    return CodeChange(
        id=uuid4(),
        tenant_id=TENANT,
        old_code=old,
        new_code=new,
        effective_from=start,
        effective_to=end,
        created_at=NOW,
        updated_at=NOW,
    )


async def test_code_history_follows_the_date_of_service() -> None:
    walk = Crosswalk(MemoryCrosswalkStore(), now=lambda: NOW)
    row = await walk.add(TENANT, USER, change(" k0001 ", "K0002", date(2026, 7, 1)))
    assert (row.old_code, row.new_code) == ("K0001", "K0002")
    rows = await walk.changes(TENANT)
    assert code_on("K0001", date(2026, 6, 30), rows) == "K0001"
    assert code_on("K0001", date(2026, 7, 1), rows) == "K0002"

    before = await walk.warnings(TENANT, ["K0002"], date(2026, 6, 1))
    assert [(w.kind, w.use_code) for w in before] == [("not_yet", "K0001")]
    after = await walk.warnings(TENANT, ["K0001", "K0002"], date(2026, 8, 1))
    assert [(w.kind, w.code, w.use_code) for w in after] == [("replaced", "K0001", "K0002")]
    assert await walk.warnings(TENANT, ["A7030"], date(2026, 8, 1)) == []


async def test_an_ended_change_no_longer_warns_and_overlaps_are_refused() -> None:
    walk = Crosswalk(MemoryCrosswalkStore(), now=lambda: NOW)
    await walk.add(TENANT, USER, change("K0001", "K0002", date(2026, 1, 1), date(2026, 6, 30)))
    assert await walk.warnings(TENANT, ["K0001"], date(2026, 7, 1)) == []
    with pytest.raises(ValidationError, match="already has a change"):
        await walk.add(TENANT, USER, change("K0001", "K0003", date(2026, 6, 1)))
    later = await walk.add(TENANT, USER, change("K0001", "K0003", date(2026, 7, 1)))
    assert code_on("K0001", date(2026, 8, 1), await walk.changes(TENANT)) == later.new_code
    with pytest.raises(ValidationError, match="different codes"):
        await walk.add(TENANT, USER, change("K0004", "K0004", date(2026, 1, 1)))
