"""The work queue use cases: notes, tasks and "Needs you" items on any record, for the
modules that raise and settle them (Intake) and for the organization's people.

Who may do it is decided before the call, by the route's permission or by the calling
module. Every call names the organization, and a note, task or item that is not that
organization's is answered as not found. A person may take a task, or give it up; giving it
to someone else is for administrators, as it is in Intake, and the person given it must be
one of the organization's people. Nothing is ever deleted.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from connect.modules.reference.domain.lists import allows
from connect.modules.workqueue.application.organize import WorkOrganizer, queue_of
from connect.modules.workqueue.application.ports import (
    ItemResponder,
    ListSource,
    Members,
    Teams,
    WorkStore,
)
from connect.modules.workqueue.domain.work import (
    Audience,
    Item,
    ItemCounts,
    Note,
    Priority,
    Task,
    TaskAction,
    TaskEvent,
    TaskStatus,
    check_note_edit,
    check_request,
    check_task_move,
    clean_date,
    clean_note_text,
    clean_record_type,
    clean_resolution,
    clean_title,
    expire,
    respond,
    seen_key,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.time import utcnow

MAX_PAGE = 200
TaskView = Literal["all", "mine", "unassigned", "overdue", "teams"]
ItemView = Literal["all", "mine"]
ITEM_SEEN = "workqueue_item"


@dataclass(frozen=True, slots=True)
class SeenItem:
    item: Item
    seen: bool
    """This person marked it seen."""


class WorkQueueService:
    def __init__(
        self,
        store: WorkStore,
        lists: ListSource,
        members: Members,
        *,
        self_settling: Collection[str] = (),
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
        teams: Teams | None = None,
        responders: Mapping[str, ItemResponder] | None = None,
        organizer: WorkOrganizer | None = None,
    ) -> None:
        self._store = store
        # Reasons per note type, buckets and queues; without it none of them apply.
        self._organizer = organizer
        # The modules told, in the same transaction, what a person did with their item.
        self._responders = dict(responders or {})
        self._lists = lists
        self._members = members
        # Teams a task can be given to; without them, tasks go to people only.
        self._teams = teams
        self._self_settling = frozenset(self_settling)
        self._now = now
        self._new_id = new_id

    def now(self) -> datetime:
        """The server's time, by which a task is overdue."""
        return self._now()

    # ---- what a module (Intake) uses ---------------------------------------------------

    async def raise_item(self, item: Item) -> None:
        """Raise an item. What it asks of a person (its actions, who it is for, when it is
        due and when it lapses) is checked; an item that asks nothing is kept as before."""
        checked = check_request(replace(item, record_type=clean_record_type(item.record_type)))
        if (
            not checked.actions
            and checked.raised_by_module in self._responders
            and checked.raised_by_module not in self._self_settling
        ):
            # A module whose items a person closes directly, and that hears the answer: its
            # items may be marked reviewed from the inbox too.
            checked = replace(checked, actions=("review",))
        await self._store.add_item(checked)
        queue = queue_of(checked.bucket)
        if queue and checked.assigned_to is None and self._organizer is not None:
            await self._organizer.assign_from_queue(checked.tenant_id, queue, "item", checked.id)

    def responds(self, module: str) -> bool:
        """Whether a module told the work queue how to take a person's answer, so its
        items may ask something (approve, reject, answer, review)."""
        return module in self._responders

    async def _scope(self, tenant_id: UUID, by: UUID, mine: bool) -> tuple[str, ...] | None:
        if self._organizer is None:
            return None
        return await self._organizer.list_scope(tenant_id, by, mine)

    async def get_item(self, tenant_id: UUID, item_id: UUID) -> Item | None:
        return await self._store.get_item(tenant_id, item_id)

    async def update_item(self, item: Item) -> None:
        """The module's own settling of its item: its state, assignee and resolution."""
        await self._store.save_item(item)

    async def module_items(
        self,
        tenant_id: UUID,
        *,
        module: str,
        open_only: bool = True,
        record_type: str | None = None,
        record_id: UUID | None = None,
    ) -> list[Item]:
        """The items a module raised, oldest first."""
        found, _total = await self._store.items(
            tenant_id,
            open_only=open_only,
            module=module,
            record_type=record_type,
            record_id=record_id,
            kind="",
            severity="",
            newest_first=False,
            limit=2000,
            offset=0,
        )
        return found

    async def record_note(self, note: Note) -> None:
        """Keep a note a module wrote or took from a person. Its own checks were made."""
        await self._store.add_note(replace(note, record_type=clean_record_type(note.record_type)))

    async def get_note(self, tenant_id: UUID, note_id: UUID) -> Note | None:
        return await self._store.get_note(tenant_id, note_id)

    async def update_note(self, note: Note) -> None:
        """A module's change of a note's state, assignee or date needed. The text is kept."""
        found = await self._existing_note(note.tenant_id, note.id)
        await self._store.save_note(
            replace(
                found,
                state=note.state,
                assigned_to=note.assigned_to,
                needed_by=note.needed_by,
                closed_at=note.closed_at,
                closed_by=note.closed_by,
            )
        )

    async def module_notes(
        self,
        tenant_id: UUID,
        *,
        record_type: str,
        record_id: UUID | None = None,
        open_only: bool = False,
    ) -> list[Note]:
        """The notes on one kind of record, or on one record, newest first."""
        found, _total = await self._store.notes(
            tenant_id,
            record_type=record_type,
            record_id=record_id,
            open_only=open_only,
            limit=1000,
            offset=0,
        )
        return sorted(found, key=lambda note: note.created_at, reverse=True)

    async def seen(self, tenant_id: UUID, keys: Sequence[str]) -> bool:
        """Whether anything was already marked with any of these keys."""
        return bool(await self._store.seen(tenant_id, keys))

    async def mark_seen(
        self,
        tenant_id: UUID,
        keys: Sequence[str],
        record_type: str,
        record_id: UUID,
        by: UUID | None = None,
    ) -> None:
        await self._store.mark_seen(tenant_id, keys, clean_record_type(record_type), record_id, by)

    # ---- notes, for people --------------------------------------------------------------

    async def _existing_note(self, tenant_id: UUID, note_id: UUID) -> Note:
        found = await self._store.get_note(tenant_id, note_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that note is not in your records")
        return found

    async def notes_of(
        self,
        tenant_id: UUID,
        record_type: str,
        record_id: UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Note], int]:
        return await self._store.notes(
            tenant_id,
            record_type=clean_record_type(record_type),
            record_id=record_id,
            open_only=False,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def _listed(self, tenant_id: UUID, key: str, code: str, what: str) -> str:
        code = code.strip()
        if code and not allows(await self._lists.current(tenant_id), key, code):
            raise ValidationError(f"choose {what} from the list")
        return code

    async def add_note(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        record_type: str,
        record_id: UUID,
        text: str,
        kind: str = "",
        reason: str = "",
        severity: str = "",
        pinned: bool = False,
        assigned_to: UUID | None = None,
        needed_by: str = "",
    ) -> Note:
        """A note on a record. Given to a person and with a date needed, it is a small task:
        a person gives it to themselves, an administrator to any of the organization's
        people."""
        await self._may_give(tenant_id, by, assigned_to, what="a note")
        if self._organizer is not None:
            await self._organizer.check_reason(tenant_id, kind.strip(), reason.strip())
        note = Note(
            id=self._new_id(),
            tenant_id=tenant_id,
            record_type=clean_record_type(record_type),
            record_id=record_id,
            kind=await self._listed(tenant_id, "note_type", kind, "the note type"),
            reason=await self._listed(tenant_id, "note_reason", reason, "the reason"),
            severity=await self._listed(tenant_id, "note_severity", severity, "the severity"),
            text=clean_note_text(text),
            created_by=by,
            created_at=self._now(),
            pinned=pinned,
            assigned_to=assigned_to,
            needed_by=clean_date(needed_by, "the date needed"),
        )
        await self._store.add_note(note)
        return note

    async def close_note(self, tenant_id: UUID, by: UUID, note_id: UUID) -> Note:
        """Close a note: what it asked for is done. Its text is kept. Closing it again
        changes nothing."""
        found = await self._existing_note(tenant_id, note_id)
        if found.state == "closed":
            return found
        closed = replace(found, state="closed", closed_at=self._now(), closed_by=by)
        await self._store.save_note(closed)
        return closed

    async def correct_note(self, tenant_id: UUID, by: UUID, note_id: UUID, text: str) -> Note:
        """The author corrects the text within 15 minutes; after that a note is never
        changed."""
        found = await self._existing_note(tenant_id, note_id)
        now = self._now()
        check_note_edit(found, by, now)
        changed = replace(found, text=clean_note_text(text), updated_at=now)
        await self._store.save_note(changed)
        return changed

    async def pin_note(self, tenant_id: UUID, note_id: UUID, pinned: bool) -> Note:
        found = await self._existing_note(tenant_id, note_id)
        changed = replace(found, pinned=pinned)
        if changed != found:
            await self._store.save_note(changed)
        return changed

    # ---- tasks ---------------------------------------------------------------------------

    async def _administrator(self, tenant_id: UUID, user_id: UUID) -> bool:
        return await self._members.role(tenant_id, user_id) in ("owner", "admin")

    async def _may_give(
        self, tenant_id: UUID, by: UUID, to: UUID | None, *, what: str = "a task"
    ) -> None:
        """A person takes a task, a note or an item, or leaves it unassigned; an
        administrator may give it to any of the organization's people."""
        if to is None or to == by:
            return
        if not await self._administrator(tenant_id, by):
            raise PermissionDeniedError(f"only an administrator gives {what} to someone else")
        if await self._members.role(tenant_id, to) is None:
            raise ValidationError("that person is not one of your people")

    async def _event(
        self,
        task: Task,
        action: TaskAction,
        by: UUID | None,
        *,
        before: TaskStatus | None = None,
        reason: str = "",
    ) -> None:
        await self._store.add_task_event(
            TaskEvent(
                id=self._new_id(),
                tenant_id=task.tenant_id,
                task_id=task.id,
                at=task.updated_at,
                action=action,
                by_user=by,
                from_status=before,
                to_status=task.status,
                assigned_to=task.assigned_to,
                reason=reason,
            )
        )

    async def _locked_task(self, tenant_id: UUID, task_id: UUID) -> Task:
        found = await self._store.lock_task(tenant_id, task_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that task is not in your records")
        return found

    async def task(self, tenant_id: UUID, task_id: UUID) -> Task:
        found = await self._store.get_task(tenant_id, task_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that task is not in your records")
        return found

    async def tasks(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        view: TaskView = "all",
        record_type: str | None = None,
        record_id: UUID | None = None,
        status: TaskStatus | None = None,
        limit: int = 50,
        offset: int = 0,
        my_buckets: bool = False,
        due_today: bool = False,
    ) -> tuple[list[Task], int]:
        """Mine, unassigned, overdue (open and due before today), my teams' or all, by
        record. `my_buckets`: only the person's buckets (always so when the organization
        enforces buckets for people who are not administrators). `due_today`: only open
        tasks due today."""
        today = self._now().date().isoformat()
        buckets = await self._scope(tenant_id, by, my_buckets)
        if view == "teams":
            mine = await self._teams.teams_of(tenant_id, by) if self._teams is not None else None
            if not mine:
                return [], 0
            return await self._store.tasks(
                tenant_id,
                assigned_to=None,
                unassigned=False,
                due_before=None,
                record_type=clean_record_type(record_type) if record_type else None,
                record_id=record_id,
                status=status,
                limit=max(1, min(limit, MAX_PAGE)),
                offset=max(0, offset),
                team_ids=tuple(sorted(mine)),
                buckets=buckets,
            )
        if due_today:
            found, _ = await self._store.tasks(
                tenant_id,
                assigned_to=by if view == "mine" else None,
                unassigned=view == "unassigned",
                due_before=None,
                record_type=clean_record_type(record_type) if record_type else None,
                record_id=record_id,
                status="open",
                limit=2000,
                offset=0,
                buckets=buckets,
            )
            todays = [task for task in found if task.due_on == today]
            start = max(0, offset)
            return todays[start : start + max(1, min(limit, MAX_PAGE))], len(todays)
        return await self._store.tasks(
            tenant_id,
            assigned_to=by if view == "mine" else None,
            unassigned=view == "unassigned",
            due_before=today if view == "overdue" else None,
            record_type=clean_record_type(record_type) if record_type else None,
            record_id=record_id,
            status="open" if view == "overdue" else status,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
            buckets=buckets,
        )

    async def add_task(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        title: str,
        record_type: str,
        record_id: UUID,
        assigned_to: UUID | None = None,
        due_on: str = "",
        priority: Priority = "normal",
        assigned_team_id: UUID | None = None,
        bucket: str = "",
    ) -> Task:
        await self._may_give(tenant_id, by, assigned_to)
        if assigned_team_id is not None:
            await self._may_give_team(tenant_id, by, assigned_team_id)
        now = self._now()
        task = Task(
            id=self._new_id(),
            tenant_id=tenant_id,
            title=clean_title(title),
            record_type=clean_record_type(record_type),
            record_id=record_id,
            created_by=by,
            created_at=now,
            updated_at=now,
            assigned_to=assigned_to,
            due_on=clean_date(due_on, "the due date"),
            priority=priority,
            assigned_team_id=assigned_team_id,
            bucket=bucket.strip()[:120],
        )
        await self._store.add_task(task)
        await self._event(task, "added", by)
        queue = queue_of(task.bucket)
        if (
            queue
            and assigned_to is None
            and self._organizer is not None
            and await self._organizer.assign_from_queue(tenant_id, queue, "task", task.id)
        ):
            task = await self.task(tenant_id, task.id)
            if task.assigned_to is not None:
                await self._event(task, "assigned", None, before=task.status, reason="queue")
        return task

    async def change_task(
        self,
        tenant_id: UUID,
        by: UUID,
        task_id: UUID,
        *,
        title: str,
        due_on: str,
        priority: Priority,
    ) -> Task:
        found = await self._locked_task(tenant_id, task_id)
        if found.status != "open":
            raise ConflictError("a task that is done or cancelled is changed only after reopening")
        changed = replace(
            found,
            title=clean_title(title),
            due_on=clean_date(due_on, "the due date"),
            priority=priority,
            updated_at=self._now(),
        )
        await self._store.save_task(changed)
        await self._event(changed, "changed", by, before=found.status)
        return changed

    async def assign_task(self, tenant_id: UUID, by: UUID, task_id: UUID, to: UUID | None) -> Task:
        found = await self._locked_task(tenant_id, task_id)
        if found.status != "open":
            raise ConflictError("a task that is done or cancelled is not reassigned")
        await self._may_give(tenant_id, by, to)
        changed = replace(found, assigned_to=to, updated_at=self._now())
        await self._store.save_task(changed)
        await self._event(changed, "assigned", by, before=found.status)
        return changed

    async def _may_give_team(self, tenant_id: UUID, by: UUID, team_id: UUID) -> None:
        """Anyone gives a task to a team they are in or manage; an administrator to any of
        the organization's active teams."""
        if self._teams is None or not await self._teams.takes_work(tenant_id, team_id):
            raise ValidationError("that team is not one of your active teams")
        if team_id in await self._teams.teams_of(tenant_id, by):
            return
        if not await self._administrator(tenant_id, by):
            raise PermissionDeniedError(
                "only an administrator gives a task to a team you are not in"
            )

    async def give_task_to_team(
        self, tenant_id: UUID, by: UUID, task_id: UUID, team_id: UUID | None
    ) -> Task:
        """Give an open task to a team, where anyone in it may take it, or take the team off
        it. The person it is assigned to, if any, keeps it."""
        found = await self._locked_task(tenant_id, task_id)
        if found.status != "open":
            raise ConflictError("a task that is done or cancelled is not reassigned")
        if team_id is not None:
            await self._may_give_team(tenant_id, by, team_id)
        elif found.assigned_team_id is not None:
            await self._may_give_team(tenant_id, by, found.assigned_team_id)
        if found.assigned_team_id == team_id:
            return found
        changed = replace(found, assigned_team_id=team_id, updated_at=self._now())
        await self._store.save_task(changed)
        await self._event(
            changed, "assigned", by, before=found.status, reason="team" if team_id else "no team"
        )
        return changed

    async def move_task(
        self, tenant_id: UUID, by: UUID, task_id: UUID, to: TaskStatus, *, reason: str = ""
    ) -> Task:
        """Complete, cancel or reopen a task, with who and when kept."""
        found = await self._locked_task(tenant_id, task_id)
        check_task_move(found.status, to)
        cleaned = " ".join(reason.split())[:500]
        if to == "cancelled" and not cleaned:
            raise ValidationError("say why the task is cancelled")
        now = self._now()
        changed = replace(
            found,
            status=to,
            updated_at=now,
            done_at=now if to == "done" else None,
            done_by=by if to == "done" else None,
        )
        await self._store.save_task(changed)
        action: TaskAction = (
            "done" if to == "done" else "cancelled" if to == "cancelled" else "reopened"
        )
        await self._event(changed, action, by, before=found.status, reason=cleaned)
        return changed

    async def task_history(self, tenant_id: UUID, task_id: UUID) -> list[TaskEvent]:
        found = await self.task(tenant_id, task_id)
        return await self._store.task_events(tenant_id, found.id)

    # ---- "Needs you" items, for people ---------------------------------------------------

    async def open_items(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        kind: str = "",
        severity: str = "",
        limit: int = 50,
        offset: int = 0,
        view: ItemView = "all",
        raised_by: str = "",
        my_buckets: bool = False,
    ) -> tuple[list[SeenItem], int, ItemCounts]:
        """Open items newest first, from every AI employee and module, whether this person
        has seen each, how many fit, and the counts of all open items by kind and severity.
        `mine`: only those given to this person, their role or one of their teams."""
        found, total = await self._store.items(
            tenant_id,
            open_only=True,
            module=None,
            record_type=None,
            record_id=None,
            kind=kind.strip(),
            severity=severity.strip(),
            newest_first=True,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
            raised_by=raised_by.strip(),
            audience=await self.audience(tenant_id, by) if view == "mine" else None,
            buckets=await self._scope(tenant_id, by, my_buckets),
        )
        marks = await self._store.seen(tenant_id, [seen_key(item.id, by) for item in found])
        seen = [SeenItem(item, seen_key(item.id, by) in marks) for item in found]
        return seen, total, await self._store.item_counts(tenant_id)

    async def _existing_item(self, tenant_id: UUID, item_id: UUID) -> Item:
        found = await self._store.get_item(tenant_id, item_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that item is not in your records")
        return found

    async def close_item(self, tenant_id: UUID, by: UUID, item_id: UUID, resolution: str) -> Item:
        """A person settles an item directly. An item whose module settles its own (Intake's,
        on its "Needs you" screen) is refused here, so its work does not stall."""
        found = await self._existing_item(tenant_id, item_id)
        if found.state != "open":
            raise ConflictError("this item was already settled")
        if found.raised_by_module in self._self_settling:
            raise ConflictError(
                f"settle this item where {found.raised_by_module} asks for it, so its work goes on"
            )
        closed = replace(
            found,
            state="resolved",
            closed_at=self._now(),
            closed_by=by,
            resolution=clean_resolution(resolution),
        )
        await self._store.save_item(closed)
        return closed

    async def assign_item(
        self, tenant_id: UUID, by: UUID, item_id: UUID, to: UUID | None
    ) -> SeenItem:
        """Take an open item, leave it unassigned, or (administrators) give it to one of the
        organization's people. Giving an item never settles it, so an item its module
        settles itself may be given too."""
        found = await self._existing_item(tenant_id, item_id)
        if found.state != "open":
            raise ConflictError("this item was already settled")
        await self._may_give(tenant_id, by, to, what="an item")
        changed = replace(found, assigned_to=to)
        if changed != found:
            await self._store.save_item(changed)
        key = seen_key(found.id, by)
        return SeenItem(changed, key in await self._store.seen(tenant_id, [key]))

    async def audience(self, tenant_id: UUID, user_id: UUID) -> Audience:
        teams = (
            await self._teams.teams_of(tenant_id, user_id)
            if self._teams is not None
            else frozenset[UUID]()
        )
        return Audience(user_id, await self._members.role(tenant_id, user_id), teams)

    async def respond_item(
        self, tenant_id: UUID, by: UUID, item_id: UUID, action: str, answer: str = ""
    ) -> SeenItem:
        """A person approves, rejects, answers or reviews an open item, as it asks. An item
        given to a person, a role or a team is for them; an administrator may act on any.
        The module that raised it is told in the same transaction, and goes on."""
        found = await self._existing_item(tenant_id, item_id)
        if not found.actions:
            raise ConflictError("this item asks for nothing here; settle it where it asks")
        audience = await self.audience(tenant_id, by)
        given = found.assigned_to or found.assigned_role or found.assigned_team_id
        if (
            given
            and not found.directed_at(by, audience.role, audience.teams)
            and audience.role not in ("owner", "admin")
        ):
            raise PermissionDeniedError("this item is for someone else")
        responder = self._responders.get(found.raised_by_module)
        if responder is None and found.raised_by_module in self._self_settling:
            raise ConflictError(
                f"settle this item where {found.raised_by_module} asks for it, so its work goes on"
            )
        done = respond(found, action=action, answer=answer, by=by, at=self._now())
        await self._store.save_item(done)
        if responder is not None:
            await responder.item_answered(done)
            if found.raised_by_module in self._self_settling:
                # The module settled it its own way (or kept it open while it waits).
                return SeenItem(await self._store.get_item(tenant_id, item_id) or done, True)
        return SeenItem(done, True)

    async def expire_lapsed(self, tenant_id: UUID, *, limit: int = 500) -> int:
        """Open items whose time to act has passed: each is raised to urgent, withdrawn or
        kept as its module asked; never approved or rejected. Its module is told when it
        is withdrawn. Returns how many lapsed."""
        now = self._now()
        lapsed = await self._store.lapsed_items(tenant_id, now, limit)
        for item in lapsed:
            changed = expire(item, now)
            await self._store.save_item(changed)
            responder = self._responders.get(item.raised_by_module)
            if changed.state == "withdrawn" and responder is not None:
                await responder.item_answered(changed)
        return len(lapsed)

    def settles_here(self, item: Item) -> bool:
        """Whether a person may close the item directly: its module does not settle its
        own."""
        return item.raised_by_module not in self._self_settling

    async def mark_item_seen(self, tenant_id: UUID, by: UUID, item_id: UUID) -> SeenItem:
        found = await self._existing_item(tenant_id, item_id)
        await self._store.mark_seen(tenant_id, [seen_key(found.id, by)], ITEM_SEEN, found.id, by)
        return SeenItem(found, True)
