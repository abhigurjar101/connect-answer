"""Organizing work kept in memory, for tests. Synthetic data only."""

from __future__ import annotations

import builtins
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from connect.modules.workqueue.domain.organize import (
    Assignment,
    NoteComment,
    Queue,
    Reminder,
    Shift,
    TaskCounts,
    WorkSettings,
)
from connect.modules.workqueue.tests.fakes import MemoryWorkStore


class MemoryOrganizeStore:
    def __init__(self, work: MemoryWorkStore) -> None:
        self.work = work
        self.comment_rows: list[NoteComment] = []
        self.links: dict[tuple[UUID, str], tuple[str, ...]] = {}
        self.bucket_rows: dict[tuple[UUID, UUID], tuple[str, ...]] = {}
        self.settings_rows: dict[UUID, WorkSettings] = {}
        self.queue_rows: dict[UUID, Queue] = {}
        self.shift_rows: dict[UUID, Shift] = {}
        self.assignment_rows: list[Assignment] = []
        self.reminder_rows: dict[UUID, Reminder] = {}

    async def add_comment(self, comment: NoteComment) -> None:
        self.comment_rows.append(comment)

    async def comments(self, tenant_id: UUID, note_id: UUID) -> builtins.list[NoteComment]:
        return [c for c in self.comment_rows if c.tenant_id == tenant_id and c.note_id == note_id]

    async def comment_counts(
        self, tenant_id: UUID, note_ids: builtins.list[UUID]
    ) -> dict[UUID, int]:
        counts: dict[UUID, int] = {}
        for c in self.comment_rows:
            if c.tenant_id == tenant_id and c.note_id in note_ids:
                counts[c.note_id] = counts.get(c.note_id, 0) + 1
        return counts

    async def reason_links(self, tenant_id: UUID) -> dict[str, tuple[str, ...]]:
        return {t: r for (tid, t), r in self.links.items() if tid == tenant_id and r}

    async def set_reason_links(
        self, tenant_id: UUID, note_type: str, reasons: tuple[str, ...]
    ) -> None:
        self.links[(tenant_id, note_type)] = reasons

    async def buckets_of(self, tenant_id: UUID, user_id: UUID) -> tuple[str, ...]:
        return self.bucket_rows.get((tenant_id, user_id), ())

    async def all_buckets(self, tenant_id: UUID) -> dict[UUID, tuple[str, ...]]:
        return {u: b for (t, u), b in self.bucket_rows.items() if t == tenant_id}

    async def set_buckets(
        self, tenant_id: UUID, user_id: UUID, buckets: tuple[str, ...], by: UUID
    ) -> None:
        self.bucket_rows[(tenant_id, user_id)] = buckets

    async def settings(self, tenant_id: UUID) -> WorkSettings:
        return self.settings_rows.get(tenant_id, WorkSettings(tenant_id=tenant_id))

    async def save_settings(self, settings: WorkSettings, by: UUID) -> None:
        self.settings_rows[settings.tenant_id] = settings

    async def queues(self, tenant_id: UUID) -> builtins.list[Queue]:
        return [q for q in self.queue_rows.values() if q.tenant_id == tenant_id]

    async def queue_by_key(self, tenant_id: UUID, key: str) -> Queue | None:
        return next(
            (q for q in self.queue_rows.values() if q.tenant_id == tenant_id and q.key == key),
            None,
        )

    async def save_queue(self, queue: Queue) -> None:
        self.queue_rows[queue.id] = queue

    async def shifts(self, tenant_id: UUID, queue_id: UUID | None = None) -> builtins.list[Shift]:
        return [
            s
            for s in self.shift_rows.values()
            if s.tenant_id == tenant_id and (queue_id is None or s.queue_id == queue_id)
        ]

    async def save_shift(self, shift: Shift) -> None:
        self.shift_rows[shift.id] = shift

    async def add_assignment(self, assignment: Assignment) -> None:
        self.assignment_rows.append(assignment)

    async def last_assigned(self, tenant_id: UUID, queue_key: str) -> UUID | None:
        for a in reversed(self.assignment_rows):
            if a.tenant_id == tenant_id and a.queue_key == queue_key and a.assigned_to:
                return a.assigned_to
        return None

    async def assignments(
        self, tenant_id: UUID, queue_key: str | None, limit: int, offset: int
    ) -> tuple[builtins.list[Assignment], int]:
        found = [
            a
            for a in reversed(self.assignment_rows)
            if a.tenant_id == tenant_id and (not queue_key or a.queue_key == queue_key)
        ]
        return found[offset : offset + limit], len(found)

    async def open_counts(self, tenant_id: UUID, people: tuple[UUID, ...]) -> dict[UUID, int]:
        counts = dict.fromkeys(people, 0)
        for t in self.work.task_rows.values():
            who = t.assigned_to
            if (
                t.tenant_id == tenant_id
                and t.status == "open"
                and who is not None
                and who in counts
            ):
                counts[who] += 1
        for i in self.work.item_rows.values():
            who = i.assigned_to
            if i.tenant_id == tenant_id and i.state == "open" and who is not None and who in counts:
                counts[who] += 1
        return counts

    async def task_counts(self, tenant_id: UUID, user_id: UUID, today: str) -> TaskCounts:
        mine = [
            t
            for t in self.work.task_rows.values()
            if t.tenant_id == tenant_id and t.assigned_to == user_id and t.status == "open"
        ]
        return TaskCounts(
            due_today=sum(1 for t in mine if t.due_on == today),
            overdue=sum(1 for t in mine if t.due_on and t.due_on < today),
            open=len(mine),
        )

    async def tasks_to_remind(
        self, tenant_id: UUID, through: str, limit: int
    ) -> builtins.list[tuple[UUID, UUID, str, str]]:
        return [
            (t.id, t.assigned_to, t.due_on, t.title)
            for t in self.work.task_rows.values()
            if t.tenant_id == tenant_id
            and t.status == "open"
            and t.assigned_to is not None
            and t.due_on
            and t.due_on <= through
        ][:limit]

    async def add_reminder(self, reminder: Reminder) -> bool:
        for r in self.reminder_rows.values():
            if (r.task_id, r.kind, r.due_on) == (reminder.task_id, reminder.kind, reminder.due_on):
                return False
        self.reminder_rows[reminder.id] = reminder
        return True

    async def reminders(
        self, tenant_id: UUID, user_id: UUID, now: datetime, unread_only: bool
    ) -> builtins.list[Reminder]:
        return [
            r
            for r in self.reminder_rows.values()
            if r.tenant_id == tenant_id
            and r.user_id == user_id
            and (r.snoozed_until is None or r.snoozed_until <= now)
            and (not unread_only or r.read_at is None)
        ]

    async def mark_reminder(
        self,
        tenant_id: UUID,
        user_id: UUID,
        reminder_id: UUID,
        *,
        read_at: datetime | None,
        snoozed_until: datetime | None,
    ) -> Reminder | None:
        found = self.reminder_rows.get(reminder_id)
        if found is None or found.user_id != user_id or found.tenant_id != tenant_id:
            return None
        changed = replace(found, read_at=read_at or found.read_at, snoozed_until=snoozed_until)
        self.reminder_rows[reminder_id] = changed
        return changed
