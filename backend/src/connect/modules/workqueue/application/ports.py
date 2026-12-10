"""What the work queue use cases need from storage and from the modules around them.

Whether a person is an administrator of the organization, or one of its people at all, is
kept by `tenants`; the host wires the `Members` port, so the work queue imports no other
module but `reference`'s types.
"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from datetime import datetime
from typing import Protocol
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


class WorkStore(Protocol):
    # ---- notes
    async def add_note(self, note: Note) -> None: ...

    async def get_note(self, tenant_id: UUID, note_id: UUID) -> Note | None: ...

    async def save_note(self, note: Note) -> None:
        """Writes the state, the assignee, the date needed, the close stamps, the pin and,
        within the edit window, the text."""
        ...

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
        """Pinned first, then newest first, and how many fit in all."""
        ...

    # ---- tasks
    async def add_task(self, task: Task) -> None: ...

    async def lock_task(self, tenant_id: UUID, task_id: UUID) -> Task | None: ...

    async def get_task(self, tenant_id: UUID, task_id: UUID) -> Task | None: ...

    async def save_task(self, task: Task) -> None: ...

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
        """Soonest due first (no date last), and how many fit in all. `team_ids`: only the
        tasks given to these teams."""
        ...

    async def add_task_event(self, event: TaskEvent) -> None: ...

    async def task_events(self, tenant_id: UUID, task_id: UUID) -> builtins.list[TaskEvent]:
        """Oldest first."""
        ...

    # ---- items
    async def add_item(self, item: Item) -> None: ...

    async def get_item(self, tenant_id: UUID, item_id: UUID) -> Item | None: ...

    async def save_item(self, item: Item) -> None:
        """Writes the state, the assignee and the close stamps and resolution, the
        response and answer, the severity and the expiry stamp."""
        ...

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
        """`raised_by`: one AI employee or part of a module. `audience`: only the items
        given to that person, their role or one of their teams. `buckets`: only the items
        in one of these buckets (by tag, or `record:<type>`)."""
        ...

    async def lapsed_items(self, tenant_id: UUID, now: datetime, limit: int) -> builtins.list[Item]:
        """Open items whose expiry has passed and that have not expired yet, oldest
        first."""
        ...

    async def item_counts(self, tenant_id: UUID) -> ItemCounts:
        """The open items, by kind and by severity."""
        ...

    # ---- seen
    async def seen(self, tenant_id: UUID, keys: Sequence[str]) -> builtins.set[str]:
        """Which of these keys were already marked."""
        ...

    async def mark_seen(
        self,
        tenant_id: UUID,
        keys: Sequence[str],
        record_type: str,
        record_id: UUID,
        by: UUID | None,
    ) -> None:
        """A key already marked stays as it was."""
        ...

    # ---- merges
    async def repoint(self, tenant_id: UUID, record_type: str, from_id: UUID, to_id: UUID) -> None:
        """Every note, task and item on record `from_id` of this type now names `to_id`."""
        ...


class ItemResponder(Protocol):
    """A module that learns, in the same transaction, what a person did with an item it
    raised (approve, reject, answer, review), and goes on with its work."""

    async def item_answered(self, item: Item) -> None: ...


class ListSource(Protocol):
    """The client's lists, for a note's type, reason and severity."""

    async def current(self, tenant_id: UUID) -> tuple[ListDef, ...]: ...


class Teams(Protocol):
    """The organization's teams, asked of `identity` through the host."""

    async def teams_of(self, tenant_id: UUID, user_id: UUID) -> frozenset[UUID]:
        """The active teams the person is in or manages."""
        ...

    async def takes_work(self, tenant_id: UUID, team_id: UUID) -> bool:
        """The team is the organization's and active."""
        ...


class Members(Protocol):
    async def role(self, tenant_id: UUID, user_id: UUID) -> str | None:
        """The person's role in the organization (`owner`, `admin`, `member`), or None for
        someone who is not one of its people."""
        ...
