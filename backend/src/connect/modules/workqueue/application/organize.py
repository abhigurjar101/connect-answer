"""Organizing the work queue: comments on notes, the reasons each note type offers, the
buckets a person works, queues whose shifts hand work out automatically, "today" counts
and reminders of tasks that are due.

Setting reasons, buckets, queues, shifts and settings is for the organization's owners
and administrators. A queue hands a new unassigned task or item in its bucket
(`queue:<key>`) to someone on shift now, by its rule, and records who and why; when
nobody is on shift the work stays unassigned and the queue's manager gets a "Needs you"
item. A person can always give the work to someone else afterwards.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, time, timedelta
from typing import Literal
from uuid import UUID, uuid4

from connect.modules.reference.domain.lists import allows
from connect.modules.workqueue.application.organize_ports import OrganizeStore, StaffNotifier
from connect.modules.workqueue.application.ports import ListSource, Members, WorkStore
from connect.modules.workqueue.domain.organize import (
    Assignment,
    AssignRule,
    NoteComment,
    Queue,
    Reminder,
    Shift,
    TaskCounts,
    WorkSettings,
    clean_buckets,
    clean_comment,
    clean_days,
    clean_name,
    clean_queue_key,
    people_on_shift,
    pick,
    reminder_due,
    rule_of,
    zone_of,
)
from connect.modules.workqueue.domain.work import Item
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.time import utcnow

QUEUE_PREFIX = "queue:"
UNASSIGNED_KIND = "queue_nobody_on_shift"


class WorkOrganizer:
    def __init__(
        self,
        work: WorkStore,
        store: OrganizeStore,
        lists: ListSource,
        members: Members,
        *,
        notifier: StaffNotifier | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._work = work
        self._store = store
        self._lists = lists
        self._members = members
        self._notifier = notifier
        self._now = now
        self._new_id = new_id

    async def _admin(self, tenant_id: UUID, by: UUID) -> None:
        if await self._members.role(tenant_id, by) not in ("owner", "admin"):
            raise PermissionDeniedError("only an owner or administrator changes this")

    # ---- comments ------------------------------------------------------------------

    async def add_comment(self, tenant_id: UUID, by: UUID, note_id: UUID, text: str) -> NoteComment:
        """A comment on a note, by the person signed in. Only added; a closed note still
        takes comments, so the history stays in one place."""
        note = await self._work.get_note(tenant_id, note_id)
        if note is None:
            raise NotFoundError("that note is not in your records")
        comment = NoteComment(
            id=self._new_id(),
            tenant_id=tenant_id,
            note_id=note.id,
            text=clean_comment(text),
            created_by=by,
            created_at=self._now(),
        )
        await self._store.add_comment(comment)
        return comment

    async def comments(self, tenant_id: UUID, note_id: UUID) -> list[NoteComment]:
        if await self._work.get_note(tenant_id, note_id) is None:
            raise NotFoundError("that note is not in your records")
        return await self._store.comments(tenant_id, note_id)

    async def comment_counts(self, tenant_id: UUID, note_ids: list[UUID]) -> dict[UUID, int]:
        return await self._store.comment_counts(tenant_id, note_ids) if note_ids else {}

    # ---- reasons per note type -----------------------------------------------------

    async def reason_links(self, tenant_id: UUID) -> dict[str, tuple[str, ...]]:
        return await self._store.reason_links(tenant_id)

    async def set_reason_links(
        self, tenant_id: UUID, by: UUID, note_type: str, reasons: list[str]
    ) -> tuple[str, ...]:
        """The reasons a note type offers. None at all: the type offers every reason."""
        await self._admin(tenant_id, by)
        lists = await self._lists.current(tenant_id)
        code = note_type.strip()
        if not code or not allows(lists, "note_type", code):
            raise ValidationError("choose the note type from the list")
        cleaned = tuple(dict.fromkeys(r.strip() for r in reasons if r.strip()))
        for reason in cleaned:
            if not allows(lists, "note_reason", reason):
                raise ValidationError(f"the reason {reason} is not on the reason list")
        await self._store.set_reason_links(tenant_id, code, cleaned)
        return cleaned

    async def check_reason(self, tenant_id: UUID, kind: str, reason: str) -> None:
        """A reason must be one its note type offers, when the type names any."""
        if not kind or not reason:
            return
        offered = (await self._store.reason_links(tenant_id)).get(kind)
        if offered and reason not in offered:
            raise ValidationError("choose a reason this note type offers")

    # ---- buckets and settings ------------------------------------------------------

    async def buckets_of(self, tenant_id: UUID, user_id: UUID) -> tuple[str, ...]:
        return await self._store.buckets_of(tenant_id, user_id)

    async def all_buckets(self, tenant_id: UUID) -> dict[UUID, tuple[str, ...]]:
        return await self._store.all_buckets(tenant_id)

    async def set_buckets(
        self, tenant_id: UUID, by: UUID, user_id: UUID, buckets: list[str]
    ) -> tuple[str, ...]:
        await self._admin(tenant_id, by)
        if await self._members.role(tenant_id, user_id) is None:
            raise ValidationError("that person is not one of your people")
        cleaned = clean_buckets(buckets)
        await self._store.set_buckets(tenant_id, user_id, cleaned, by)
        return cleaned

    async def list_scope(
        self, tenant_id: UUID, user_id: UUID, mine: bool
    ) -> tuple[str, ...] | None:
        """The buckets a list is limited to: the person's own when they ask for "my
        buckets", or always when the organization enforces buckets and the person is not
        an administrator. None: not limited."""
        settings = await self._store.settings(tenant_id)
        enforced = settings.enforce_buckets and await self._members.role(
            tenant_id, user_id
        ) not in (
            "owner",
            "admin",
        )
        if not mine and not enforced:
            return None
        return await self._store.buckets_of(tenant_id, user_id)

    async def settings(self, tenant_id: UUID) -> WorkSettings:
        return await self._store.settings(tenant_id)

    async def save_settings(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        enforce_buckets: bool,
        reminders_on: bool,
        remind_hours_before: int,
        email_reminders: bool,
    ) -> WorkSettings:
        await self._admin(tenant_id, by)
        if not 1 <= remind_hours_before <= 168:
            raise ValidationError("remind between 1 and 168 hours before")
        settings = WorkSettings(
            tenant_id=tenant_id,
            enforce_buckets=enforce_buckets,
            reminders_on=reminders_on,
            remind_hours_before=remind_hours_before,
            email_reminders=email_reminders,
        )
        await self._store.save_settings(settings, by)
        return settings

    # ---- queues and shifts ---------------------------------------------------------

    async def queues(self, tenant_id: UUID) -> list[Queue]:
        return await self._store.queues(tenant_id)

    async def _queue(self, tenant_id: UUID, queue_id: UUID) -> Queue:
        for queue in await self._store.queues(tenant_id):
            if queue.id == queue_id:
                return queue
        raise NotFoundError("that queue is not in your records")

    async def save_queue(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        queue_id: UUID | None,
        key: str,
        name: str,
        rule: str,
        manager_id: UUID | None,
        active: bool,
    ) -> Queue:
        await self._admin(tenant_id, by)
        if manager_id is not None and await self._members.role(tenant_id, manager_id) is None:
            raise ValidationError("the manager must be one of your people")
        cleaned_key = clean_queue_key(key)
        same = await self._store.queue_by_key(tenant_id, cleaned_key)
        if queue_id is None:
            if same is not None:
                raise ConflictError("a queue with that key already exists")
            queue = Queue(
                id=self._new_id(),
                tenant_id=tenant_id,
                key=cleaned_key,
                name=clean_name(name, "queue"),
                rule=rule_of(rule),
                manager_id=manager_id,
                active=active,
                created_at=self._now(),
            )
        else:
            found = await self._queue(tenant_id, queue_id)
            if found.key != cleaned_key:
                raise ValidationError("a queue's key is kept; make a new queue instead")
            queue = replace(
                found,
                name=clean_name(name, "queue"),
                rule=rule_of(rule),
                manager_id=manager_id,
                active=active,
            )
        await self._store.save_queue(queue)
        return queue

    async def shifts(self, tenant_id: UUID, queue_id: UUID | None = None) -> list[Shift]:
        return await self._store.shifts(tenant_id, queue_id)

    async def save_shift(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        shift_id: UUID | None,
        queue_id: UUID,
        name: str,
        days: list[int],
        starts: str,
        ends: str,
        time_zone: str,
        branch_id: UUID | None,
        members: list[UUID],
        active: bool,
    ) -> Shift:
        await self._admin(tenant_id, by)
        await self._queue(tenant_id, queue_id)
        zone_of(time_zone)
        try:
            start, end = time.fromisoformat(starts), time.fromisoformat(ends)
        except ValueError as error:
            raise ValidationError("give the start and end as hours and minutes") from error
        if start == end:
            raise ValidationError("a shift's start and end differ")
        people = tuple(dict.fromkeys(members))
        for person in people:
            if await self._members.role(tenant_id, person) is None:
                raise ValidationError("everyone on a shift must be one of your people")
        if shift_id is not None and not any(
            s.id == shift_id for s in await self._store.shifts(tenant_id)
        ):
            raise NotFoundError("that shift is not in your records")
        shift = Shift(
            id=shift_id or self._new_id(),
            tenant_id=tenant_id,
            queue_id=queue_id,
            name=clean_name(name, "shift"),
            days=clean_days(days),
            starts=start.replace(second=0, microsecond=0),
            ends=end.replace(second=0, microsecond=0),
            time_zone=time_zone,
            branch_id=branch_id,
            members=people,
            active=active,
        )
        await self._store.save_shift(shift)
        return shift

    async def on_shift_now(self, tenant_id: UUID, queue_id: UUID) -> tuple[UUID, ...]:
        return people_on_shift(await self._store.shifts(tenant_id, queue_id), self._now())

    async def assignments(
        self, tenant_id: UUID, queue_key: str | None, limit: int = 50, offset: int = 0
    ) -> tuple[list[Assignment], int]:
        return await self._store.assignments(
            tenant_id, queue_key, max(1, min(limit, 200)), max(0, offset)
        )

    async def assign_from_queue(
        self,
        tenant_id: UUID,
        queue_key: str,
        target_type: Literal["task", "item"],
        target_id: UUID,
    ) -> Assignment | None:
        """Hand an unassigned task or item to someone on the queue's shift now, by the
        queue's rule, and record it. Nobody on shift: it stays unassigned, the record
        says so and the manager is asked. An inactive or unknown queue does nothing."""
        queue = await self._store.queue_by_key(tenant_id, clean_queue_key(queue_key))
        if queue is None or not queue.active:
            return None
        now = self._now()
        on = people_on_shift(await self._store.shifts(tenant_id, queue.id), now)
        chosen = pick(
            queue.rule,
            on,
            last=await self._store.last_assigned(tenant_id, queue.key),
            open_counts=await self._store.open_counts(tenant_id, on) if on else {},
        )
        if target_type == "task":
            task = await self._work.lock_task(tenant_id, target_id)
            if task is None or task.status != "open" or task.assigned_to is not None:
                return None
            if chosen.person is not None:
                await self._work.save_task(replace(task, assigned_to=chosen.person, updated_at=now))
        else:
            item = await self._work.get_item(tenant_id, target_id)
            if item is None or item.state != "open" or item.assigned_to is not None:
                return None
            if chosen.person is not None:
                await self._work.save_item(replace(item, assigned_to=chosen.person))
        record = Assignment(
            id=self._new_id(),
            tenant_id=tenant_id,
            queue_key=queue.key,
            target_type=target_type,
            target_id=target_id,
            assigned_to=chosen.person,
            rule=queue.rule,
            reason=chosen.reason,
            at=now,
        )
        await self._store.add_assignment(record)
        if chosen.person is None and queue.manager_id is not None:
            await self._work.add_item(
                Item(
                    id=self._new_id(),
                    tenant_id=tenant_id,
                    kind=UNASSIGNED_KIND,
                    record_type="workqueue_queue",
                    record_id=queue.id,
                    summary=f"New work in {queue.name} and nobody is on shift to take it",
                    raised_by="workqueue",
                    raised_by_module="workqueue",
                    opened_at=now,
                    severity="high",
                    details={"target_type": target_type, "target_id": str(target_id)},
                    assigned_to=queue.manager_id,
                    source="person",
                )
            )
        return record

    # ---- counts and reminders ------------------------------------------------------

    async def counts(self, tenant_id: UUID, user_id: UUID) -> TaskCounts:
        return await self._store.task_counts(tenant_id, user_id, self._now().date().isoformat())

    async def send_reminders(self, tenant_id: UUID, *, limit: int = 500) -> int:
        """Remind each assignee once per task, due date and kind (due soon, overdue). An
        email as well only when the organization turned it on and a sender is wired."""
        settings = await self._store.settings(tenant_id)
        if not settings.reminders_on:
            return 0
        now = self._now()
        through = (now + timedelta(hours=settings.remind_hours_before)).date().isoformat()
        sent = 0
        for task_id, person, due_on, title in await self._store.tasks_to_remind(
            tenant_id, through, limit
        ):
            kind = reminder_due(
                due_on, today=now.date(), now=now, hours_before=settings.remind_hours_before
            )
            if kind is None:
                continue
            reminder = Reminder(
                id=self._new_id(),
                tenant_id=tenant_id,
                task_id=task_id,
                user_id=person,
                kind=kind,
                due_on=due_on,
                title=title,
                created_at=now,
            )
            if not await self._store.add_reminder(reminder):
                continue
            sent += 1
            if settings.email_reminders and self._notifier is not None:
                word = "is overdue" if kind == "overdue" else "is due soon"
                await self._notifier.notify(
                    tenant_id,
                    person,
                    f"A task {word}",
                    f'Your task "{title}" {word} (due {due_on}). Open Connect Answer to see it.',
                )
        return sent

    async def reminders(
        self, tenant_id: UUID, user_id: UUID, *, unread_only: bool
    ) -> list[Reminder]:
        return await self._store.reminders(tenant_id, user_id, self._now(), unread_only)

    async def read_reminder(self, tenant_id: UUID, user_id: UUID, reminder_id: UUID) -> Reminder:
        found = await self._store.mark_reminder(
            tenant_id, user_id, reminder_id, read_at=self._now(), snoozed_until=None
        )
        if found is None:
            raise NotFoundError("that reminder is not yours")
        return found

    async def snooze_reminder(
        self, tenant_id: UUID, user_id: UUID, reminder_id: UUID, hours: int
    ) -> Reminder:
        if not 1 <= hours <= 72:
            raise ValidationError("snooze between 1 and 72 hours")
        found = await self._store.mark_reminder(
            tenant_id,
            user_id,
            reminder_id,
            read_at=None,
            snoozed_until=self._now() + timedelta(hours=hours),
        )
        if found is None:
            raise NotFoundError("that reminder is not yours")
        return found


def queue_of(bucket: str) -> str | None:
    """The queue a bucket names, if any."""
    return bucket[len(QUEUE_PREFIX) :] if bucket.startswith(QUEUE_PREFIX) else None


RULES: tuple[AssignRule, ...] = ("round_robin", "fewest_open")
