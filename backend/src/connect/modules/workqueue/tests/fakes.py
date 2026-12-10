"""The work queue kept in memory, for tests. Synthetic data only."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from connect.modules.reference.domain.lists import ListDef
from connect.modules.workqueue.domain.work import (
    Audience,
    Item,
    ItemCounts,
    Note,
    Task,
    TaskEvent,
    TaskStatus,
)


def _in_buckets(bucket: str, record_type: str, buckets: tuple[str, ...]) -> bool:
    return (bool(bucket) and bucket in buckets) or f"record:{record_type}" in buckets


class MemoryWorkStore:
    def __init__(self) -> None:
        self.note_rows: dict[UUID, Note] = {}
        self.task_rows: dict[UUID, Task] = {}
        self.events: list[TaskEvent] = []
        self.item_rows: dict[UUID, Item] = {}
        self.marks: dict[tuple[UUID, str], tuple[str, UUID, UUID | None]] = {}

    async def add_note(self, note: Note) -> None:
        self.note_rows[note.id] = note

    async def get_note(self, tenant_id: UUID, note_id: UUID) -> Note | None:
        found = self.note_rows.get(note_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_note(self, note: Note) -> None:
        self.note_rows[note.id] = note

    async def notes(
        self,
        tenant_id: UUID,
        *,
        record_type: str | None,
        record_id: UUID | None,
        open_only: bool,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Note], int]:
        found = [
            n
            for n in self.note_rows.values()
            if n.tenant_id == tenant_id
            and (record_type is None or n.record_type == record_type)
            and (record_id is None or n.record_id == record_id)
            and (not open_only or n.state == "open")
        ]
        found.sort(key=lambda n: (not n.pinned, -n.created_at.timestamp()))
        return found[offset : offset + limit], len(found)

    async def add_task(self, task: Task) -> None:
        self.task_rows[task.id] = task

    async def get_task(self, tenant_id: UUID, task_id: UUID) -> Task | None:
        found = self.task_rows.get(task_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def lock_task(self, tenant_id: UUID, task_id: UUID) -> Task | None:
        return await self.get_task(tenant_id, task_id)

    async def save_task(self, task: Task) -> None:
        self.task_rows[task.id] = task

    async def tasks(
        self,
        tenant_id: UUID,
        *,
        assigned_to: UUID | None,
        unassigned: bool,
        due_before: str | None,
        record_type: str | None,
        record_id: UUID | None,
        status: TaskStatus | None,
        limit: int,
        offset: int,
        team_ids: tuple[UUID, ...] | None = None,
        buckets: tuple[str, ...] | None = None,
    ) -> tuple[builtins.list[Task], int]:
        found = [
            t
            for t in self.task_rows.values()
            if t.tenant_id == tenant_id
            and (buckets is None or _in_buckets(t.bucket, t.record_type, buckets))
            and (assigned_to is None or t.assigned_to == assigned_to)
            and (team_ids is None or t.assigned_team_id in team_ids)
            and (not unassigned or t.assigned_to is None)
            and (due_before is None or (t.due_on != "" and t.due_on < due_before))
            and (record_type is None or t.record_type == record_type)
            and (record_id is None or t.record_id == record_id)
            and (status is None or t.status == status)
        ]
        found.sort(key=lambda t: (t.due_on == "", t.due_on, t.created_at))
        return found[offset : offset + limit], len(found)

    async def add_task_event(self, event: TaskEvent) -> None:
        self.events.append(event)

    async def task_events(self, tenant_id: UUID, task_id: UUID) -> builtins.list[TaskEvent]:
        return [e for e in self.events if e.tenant_id == tenant_id and e.task_id == task_id]

    async def add_item(self, item: Item) -> None:
        self.item_rows[item.id] = item

    async def get_item(self, tenant_id: UUID, item_id: UUID) -> Item | None:
        found = self.item_rows.get(item_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_item(self, item: Item) -> None:
        self.item_rows[item.id] = item

    async def items(
        self,
        tenant_id: UUID,
        *,
        open_only: bool,
        module: str | None,
        record_type: str | None,
        record_id: UUID | None,
        kind: str,
        severity: str,
        newest_first: bool,
        limit: int,
        offset: int,
        raised_by: str = "",
        audience: Audience | None = None,
        buckets: tuple[str, ...] | None = None,
    ) -> tuple[builtins.list[Item], int]:
        found = [
            i
            for i in self.item_rows.values()
            if i.tenant_id == tenant_id
            and (buckets is None or _in_buckets(i.bucket, i.record_type, buckets))
            and (not raised_by or i.raised_by == raised_by)
            and (audience is None or i.directed_at(audience.user_id, audience.role, audience.teams))
            and (not open_only or i.state == "open")
            and (module is None or i.raised_by_module == module)
            and (record_type is None or i.record_type == record_type)
            and (record_id is None or i.record_id == record_id)
            and (not kind or i.kind == kind)
            and (not severity or i.severity == severity)
        ]
        found.sort(key=lambda i: i.opened_at, reverse=newest_first)
        return found[offset : offset + limit], len(found)

    async def lapsed_items(self, tenant_id: UUID, now: datetime, limit: int) -> builtins.list[Item]:
        found = [
            i
            for i in self.item_rows.values()
            if i.tenant_id == tenant_id
            and i.state == "open"
            and i.expired_at is None
            and i.expires_at is not None
            and i.expires_at <= now
        ]
        found.sort(key=lambda i: i.expires_at or now)
        return found[:limit]

    async def item_counts(self, tenant_id: UUID) -> ItemCounts:
        by_kind: dict[str, int] = {}
        by_severity: dict[str, int] = {}
        by_raised_by: dict[str, int] = {}
        for item in self.item_rows.values():
            if item.tenant_id == tenant_id and item.state == "open":
                by_kind[item.kind] = by_kind.get(item.kind, 0) + 1
                by_severity[item.severity] = by_severity.get(item.severity, 0) + 1
                by_raised_by[item.raised_by] = by_raised_by.get(item.raised_by, 0) + 1
        return ItemCounts(sum(by_kind.values()), by_kind, by_severity, by_raised_by)

    async def seen(self, tenant_id: UUID, keys: Sequence[str]) -> builtins.set[str]:
        return {key for key in keys if (tenant_id, key) in self.marks}

    async def mark_seen(
        self,
        tenant_id: UUID,
        keys: Sequence[str],
        record_type: str,
        record_id: UUID,
        by: UUID | None,
    ) -> None:
        for key in keys:
            self.marks.setdefault((tenant_id, key), (record_type, record_id, by))

    async def repoint(self, tenant_id: UUID, record_type: str, from_id: UUID, to_id: UUID) -> None:
        for rows in (self.note_rows, self.task_rows, self.item_rows):
            for key, row in list(rows.items()):
                if (
                    row.tenant_id == tenant_id
                    and row.record_type == record_type
                    and row.record_id == from_id
                ):
                    rows[key] = replace(row, record_id=to_id)  # pyright: ignore[reportArgumentType]


class FixedLists:
    def __init__(self, lists: Sequence[ListDef]) -> None:
        self._lists = tuple(lists)

    async def current(self, tenant_id: UUID) -> tuple[ListDef, ...]:
        return self._lists


class FixedMembers:
    def __init__(self, roles: Mapping[UUID, str]) -> None:
        self._roles = dict(roles)

    async def role(self, tenant_id: UUID, user_id: UUID) -> str | None:
        return self._roles.get(user_id)
