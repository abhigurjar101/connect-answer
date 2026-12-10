"""What organizing work needs from storage: comments, reasons per note type, buckets,
queues and shifts, the record of hand-outs, settings and reminders."""

from __future__ import annotations

import builtins
from datetime import datetime
from typing import Protocol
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


class OrganizeStore(Protocol):
    # ---- comments and reasons
    async def add_comment(self, comment: NoteComment) -> None: ...

    async def comments(self, tenant_id: UUID, note_id: UUID) -> builtins.list[NoteComment]:
        """Oldest first."""
        ...

    async def comment_counts(
        self, tenant_id: UUID, note_ids: builtins.list[UUID]
    ) -> dict[UUID, int]: ...

    async def reason_links(self, tenant_id: UUID) -> dict[str, tuple[str, ...]]:
        """Note type code to the reason codes it offers. A type not named offers all."""
        ...

    async def set_reason_links(
        self, tenant_id: UUID, note_type: str, reasons: tuple[str, ...]
    ) -> None: ...

    # ---- buckets and settings
    async def buckets_of(self, tenant_id: UUID, user_id: UUID) -> tuple[str, ...]: ...

    async def all_buckets(self, tenant_id: UUID) -> dict[UUID, tuple[str, ...]]: ...

    async def set_buckets(
        self, tenant_id: UUID, user_id: UUID, buckets: tuple[str, ...], by: UUID
    ) -> None: ...

    async def settings(self, tenant_id: UUID) -> WorkSettings: ...

    async def save_settings(self, settings: WorkSettings, by: UUID) -> None: ...

    # ---- queues and shifts
    async def queues(self, tenant_id: UUID) -> builtins.list[Queue]: ...

    async def queue_by_key(self, tenant_id: UUID, key: str) -> Queue | None: ...

    async def save_queue(self, queue: Queue) -> None:
        """Adds or replaces by id."""
        ...

    async def shifts(
        self, tenant_id: UUID, queue_id: UUID | None = None
    ) -> builtins.list[Shift]: ...

    async def save_shift(self, shift: Shift) -> None:
        """Adds or replaces by id, with its members."""
        ...

    async def add_assignment(self, assignment: Assignment) -> None: ...

    async def last_assigned(self, tenant_id: UUID, queue_key: str) -> UUID | None: ...

    async def assignments(
        self, tenant_id: UUID, queue_key: str | None, limit: int, offset: int
    ) -> tuple[builtins.list[Assignment], int]:
        """Newest first."""
        ...

    async def open_counts(self, tenant_id: UUID, people: tuple[UUID, ...]) -> dict[UUID, int]:
        """Open tasks plus open items given to each person."""
        ...

    # ---- counts and reminders
    async def task_counts(self, tenant_id: UUID, user_id: UUID, today: str) -> TaskCounts: ...

    async def tasks_to_remind(
        self, tenant_id: UUID, through: str, limit: int
    ) -> builtins.list[tuple[UUID, UUID, str, str]]:
        """Open tasks given to a person and due on or before `through`: (task id,
        person, due date, title)."""
        ...

    async def add_reminder(self, reminder: Reminder) -> bool:
        """False when that task was already reminded of that kind for that due date."""
        ...

    async def reminders(
        self, tenant_id: UUID, user_id: UUID, now: datetime, unread_only: bool
    ) -> builtins.list[Reminder]:
        """Newest first, without those snoozed past `now`."""
        ...

    async def mark_reminder(
        self,
        tenant_id: UUID,
        user_id: UUID,
        reminder_id: UUID,
        *,
        read_at: datetime | None,
        snoozed_until: datetime | None,
    ) -> Reminder | None: ...


class StaffNotifier(Protocol):
    """An email to one of the organization's people (not a contact), wired by the host to
    the platform's email sender. Optional: without it reminders stay in the app."""

    async def notify(self, tenant_id: UUID, user_id: UUID, subject: str, text: str) -> bool: ...
