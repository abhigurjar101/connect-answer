"""Organizing work in the tenant's database (t_0082). A comment's text is sealed like a
note's: it may name a patient's health."""

from __future__ import annotations

import builtins
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.workqueue.domain.organize import (
    Assignment,
    NoteComment,
    Queue,
    Reminder,
    ReminderKind,
    Shift,
    TaskCounts,
    WorkSettings,
    rule_of,
)
from connect.modules.workqueue.infrastructure.models import WorkItemRow, WorkTaskRow
from connect.modules.workqueue.infrastructure.organize_models import (
    AssignmentRow,
    NoteCommentRow,
    PersonBucketsRow,
    QueueRow,
    ReasonLinkRow,
    ReminderRow,
    ShiftRow,
    WorkSettingsRow,
)
from connect.platform.common.time import utcnow
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place

_COMMENTS = "workqueue_note_comments"


def _queue(row: QueueRow) -> Queue:
    return Queue(
        id=row.id,
        tenant_id=row.tenant_id,
        key=row.key,
        name=row.name,
        rule=rule_of(row.rule),
        manager_id=row.manager_id,
        active=row.active,
        created_at=row.created_at,
    )


def _shift(row: ShiftRow) -> Shift:
    return Shift(
        id=row.id,
        tenant_id=row.tenant_id,
        queue_id=row.queue_id,
        name=row.name,
        days=tuple(int(d) for d in row.days),
        starts=row.starts,
        ends=row.ends,
        time_zone=row.time_zone,
        branch_id=row.branch_id,
        members=tuple(row.members or ()),
        active=row.active,
    )


def _kind(value: str) -> ReminderKind:
    return "overdue" if value == "overdue" else "due_soon"


class SqlOrganizeStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ---- comments and reasons -------------------------------------------------------

    async def add_comment(self, comment: NoteComment) -> None:
        cipher = await field_cipher(self._session)
        self._session.add(
            NoteCommentRow(
                id=comment.id,
                tenant_id=comment.tenant_id,
                note_id=comment.note_id,
                text_sealed=cipher.seal(comment.text, place(_COMMENTS, "text", comment.id)),
                created_by=comment.created_by,
                created_at=comment.created_at,
            )
        )
        await self._session.flush()

    async def comments(self, tenant_id: UUID, note_id: UUID) -> builtins.list[NoteComment]:
        rows = await self._session.scalars(
            select(NoteCommentRow)
            .where(NoteCommentRow.tenant_id == tenant_id, NoteCommentRow.note_id == note_id)
            .order_by(NoteCommentRow.created_at, NoteCommentRow.id)
        )
        cipher = await field_cipher(self._session)
        return [
            NoteComment(
                id=row.id,
                tenant_id=row.tenant_id,
                note_id=row.note_id,
                text=cipher.open(bytes(row.text_sealed), place(_COMMENTS, "text", row.id)),
                created_by=row.created_by,
                created_at=row.created_at,
            )
            for row in rows
        ]

    async def comment_counts(
        self, tenant_id: UUID, note_ids: builtins.list[UUID]
    ) -> dict[UUID, int]:
        rows = await self._session.execute(
            select(NoteCommentRow.note_id, func.count())
            .where(NoteCommentRow.tenant_id == tenant_id, NoteCommentRow.note_id.in_(note_ids))
            .group_by(NoteCommentRow.note_id)
        )
        return {note_id: int(count) for note_id, count in rows.all()}

    async def reason_links(self, tenant_id: UUID) -> dict[str, tuple[str, ...]]:
        rows = await self._session.scalars(
            select(ReasonLinkRow).where(ReasonLinkRow.tenant_id == tenant_id)
        )
        return {row.note_type: tuple(row.reasons) for row in rows if row.reasons}

    async def set_reason_links(
        self, tenant_id: UUID, note_type: str, reasons: tuple[str, ...]
    ) -> None:
        await self._session.execute(
            insert(ReasonLinkRow)
            .values(tenant_id=tenant_id, note_type=note_type, reasons=list(reasons))
            .on_conflict_do_update(
                index_elements=["tenant_id", "note_type"], set_={"reasons": list(reasons)}
            )
        )

    # ---- buckets and settings -------------------------------------------------------

    async def buckets_of(self, tenant_id: UUID, user_id: UUID) -> tuple[str, ...]:
        row = await self._session.get(PersonBucketsRow, (tenant_id, user_id))
        return tuple(row.buckets) if row is not None else ()

    async def all_buckets(self, tenant_id: UUID) -> dict[UUID, tuple[str, ...]]:
        rows = await self._session.scalars(
            select(PersonBucketsRow).where(PersonBucketsRow.tenant_id == tenant_id)
        )
        return {row.user_id: tuple(row.buckets) for row in rows}

    async def set_buckets(
        self, tenant_id: UUID, user_id: UUID, buckets: tuple[str, ...], by: UUID
    ) -> None:
        values = {"buckets": list(buckets), "updated_by": by, "updated_at": utcnow()}
        await self._session.execute(
            insert(PersonBucketsRow)
            .values(tenant_id=tenant_id, user_id=user_id, **values)
            .on_conflict_do_update(index_elements=["tenant_id", "user_id"], set_=values)
        )

    async def settings(self, tenant_id: UUID) -> WorkSettings:
        row = await self._session.get(WorkSettingsRow, tenant_id)
        if row is None:
            return WorkSettings(tenant_id=tenant_id)
        return WorkSettings(
            tenant_id=tenant_id,
            enforce_buckets=row.enforce_buckets,
            reminders_on=row.reminders_on,
            remind_hours_before=row.remind_hours_before,
            email_reminders=row.email_reminders,
        )

    async def save_settings(self, settings: WorkSettings, by: UUID) -> None:
        values: dict[str, Any] = {
            "enforce_buckets": settings.enforce_buckets,
            "reminders_on": settings.reminders_on,
            "remind_hours_before": settings.remind_hours_before,
            "email_reminders": settings.email_reminders,
            "updated_by": by,
            "updated_at": utcnow(),
        }
        await self._session.execute(
            insert(WorkSettingsRow)
            .values(tenant_id=settings.tenant_id, **values)
            .on_conflict_do_update(index_elements=["tenant_id"], set_=values)
        )

    # ---- queues and shifts ----------------------------------------------------------

    async def queues(self, tenant_id: UUID) -> builtins.list[Queue]:
        rows = await self._session.scalars(
            select(QueueRow).where(QueueRow.tenant_id == tenant_id).order_by(QueueRow.name)
        )
        return [_queue(row) for row in rows]

    async def queue_by_key(self, tenant_id: UUID, key: str) -> Queue | None:
        row = await self._session.scalar(
            select(QueueRow).where(QueueRow.tenant_id == tenant_id, QueueRow.key == key)
        )
        return _queue(row) if row is not None else None

    async def save_queue(self, queue: Queue) -> None:
        values: dict[str, Any] = {
            "name": queue.name,
            "rule": queue.rule,
            "manager_id": queue.manager_id,
            "active": queue.active,
        }
        await self._session.execute(
            insert(QueueRow)
            .values(
                id=queue.id,
                tenant_id=queue.tenant_id,
                key=queue.key,
                created_at=queue.created_at or utcnow(),
                **values,
            )
            .on_conflict_do_update(index_elements=["id"], set_=values)
        )

    async def shifts(self, tenant_id: UUID, queue_id: UUID | None = None) -> builtins.list[Shift]:
        where: list[Any] = [ShiftRow.tenant_id == tenant_id]
        if queue_id is not None:
            where.append(ShiftRow.queue_id == queue_id)
        rows = await self._session.scalars(select(ShiftRow).where(*where).order_by(ShiftRow.name))
        return [_shift(row) for row in rows]

    async def save_shift(self, shift: Shift) -> None:
        values: dict[str, Any] = {
            "queue_id": shift.queue_id,
            "name": shift.name,
            "days": list(shift.days),
            "starts": shift.starts,
            "ends": shift.ends,
            "time_zone": shift.time_zone,
            "branch_id": shift.branch_id,
            "members": list(shift.members),
            "active": shift.active,
        }
        await self._session.execute(
            insert(ShiftRow)
            .values(id=shift.id, tenant_id=shift.tenant_id, **values)
            .on_conflict_do_update(index_elements=["id"], set_=values)
        )

    async def add_assignment(self, assignment: Assignment) -> None:
        self._session.add(
            AssignmentRow(
                id=assignment.id,
                tenant_id=assignment.tenant_id,
                queue_key=assignment.queue_key,
                target_type=assignment.target_type,
                target_id=assignment.target_id,
                assigned_to=assignment.assigned_to,
                rule=assignment.rule,
                reason=assignment.reason,
                at=assignment.at,
                by_user=assignment.by,
            )
        )
        await self._session.flush()

    async def last_assigned(self, tenant_id: UUID, queue_key: str) -> UUID | None:
        return await self._session.scalar(
            select(AssignmentRow.assigned_to)
            .where(
                AssignmentRow.tenant_id == tenant_id,
                AssignmentRow.queue_key == queue_key,
                AssignmentRow.assigned_to.is_not(None),
            )
            .order_by(AssignmentRow.at.desc(), AssignmentRow.id)
            .limit(1)
        )

    async def assignments(
        self, tenant_id: UUID, queue_key: str | None, limit: int, offset: int
    ) -> tuple[builtins.list[Assignment], int]:
        where: list[Any] = [AssignmentRow.tenant_id == tenant_id]
        if queue_key:
            where.append(AssignmentRow.queue_key == queue_key)
        total = await self._session.scalar(
            select(func.count()).select_from(AssignmentRow).where(*where)
        )
        rows = await self._session.scalars(
            select(AssignmentRow)
            .where(*where)
            .order_by(AssignmentRow.at.desc(), AssignmentRow.id)
            .limit(limit)
            .offset(offset)
        )
        return [
            Assignment(
                id=row.id,
                tenant_id=row.tenant_id,
                queue_key=row.queue_key,
                target_type="item" if row.target_type == "item" else "task",
                target_id=row.target_id,
                assigned_to=row.assigned_to,
                rule=row.rule,
                reason=row.reason,
                at=row.at,
                by=row.by_user,
            )
            for row in rows
        ], int(total or 0)

    async def open_counts(self, tenant_id: UUID, people: tuple[UUID, ...]) -> dict[UUID, int]:
        counts: dict[UUID, int] = dict.fromkeys(people, 0)
        if not people:
            return counts
        tasks = await self._session.execute(
            select(WorkTaskRow.assigned_to, func.count())
            .where(
                WorkTaskRow.tenant_id == tenant_id,
                WorkTaskRow.status == "open",
                WorkTaskRow.assigned_to.in_(list(people)),
            )
            .group_by(WorkTaskRow.assigned_to)
        )
        items = await self._session.execute(
            select(WorkItemRow.assigned_to, func.count())
            .where(
                WorkItemRow.tenant_id == tenant_id,
                WorkItemRow.state == "open",
                WorkItemRow.assigned_to.in_(list(people)),
            )
            .group_by(WorkItemRow.assigned_to)
        )
        for person, count in [*tasks.all(), *items.all()]:
            if person is not None:
                counts[person] = counts.get(person, 0) + int(count)
        return counts

    # ---- counts and reminders -------------------------------------------------------

    async def task_counts(self, tenant_id: UUID, user_id: UUID, today: str) -> TaskCounts:
        base = [
            WorkTaskRow.tenant_id == tenant_id,
            WorkTaskRow.assigned_to == user_id,
            WorkTaskRow.status == "open",
        ]
        row = (
            await self._session.execute(
                select(
                    func.count().filter(WorkTaskRow.due_on == today),
                    func.count().filter(WorkTaskRow.due_on != "", WorkTaskRow.due_on < today),
                    func.count(),
                ).where(*base)
            )
        ).one()
        return TaskCounts(due_today=int(row[0]), overdue=int(row[1]), open=int(row[2]))

    async def tasks_to_remind(
        self, tenant_id: UUID, through: str, limit: int
    ) -> builtins.list[tuple[UUID, UUID, str, str]]:
        rows = await self._session.execute(
            select(WorkTaskRow.id, WorkTaskRow.assigned_to, WorkTaskRow.due_on, WorkTaskRow.title)
            .where(
                WorkTaskRow.tenant_id == tenant_id,
                WorkTaskRow.status == "open",
                WorkTaskRow.assigned_to.is_not(None),
                WorkTaskRow.due_on != "",
                WorkTaskRow.due_on <= through,
            )
            .order_by(WorkTaskRow.due_on, WorkTaskRow.id)
            .limit(limit)
        )
        found: builtins.list[tuple[UUID, UUID, str, str]] = []
        for task_id, person, due_on, title in rows.all():
            if person is not None:
                found.append((task_id, person, due_on, title))
        return found

    async def add_reminder(self, reminder: Reminder) -> bool:
        result = await self._session.execute(
            insert(ReminderRow)
            .values(
                id=reminder.id,
                tenant_id=reminder.tenant_id,
                task_id=reminder.task_id,
                user_id=reminder.user_id,
                kind=reminder.kind,
                due_on=reminder.due_on,
                created_at=reminder.created_at,
            )
            .on_conflict_do_nothing()
            .returning(ReminderRow.id)
        )
        return result.scalar() is not None

    async def _reminder(self, row: ReminderRow, title: str) -> Reminder:
        return Reminder(
            id=row.id,
            tenant_id=row.tenant_id,
            task_id=row.task_id,
            user_id=row.user_id,
            kind=_kind(row.kind),
            due_on=row.due_on,
            title=title,
            created_at=row.created_at,
            read_at=row.read_at,
            snoozed_until=row.snoozed_until,
        )

    async def reminders(
        self, tenant_id: UUID, user_id: UUID, now: datetime, unread_only: bool
    ) -> builtins.list[Reminder]:
        where: list[Any] = [
            ReminderRow.tenant_id == tenant_id,
            ReminderRow.user_id == user_id,
            or_(ReminderRow.snoozed_until.is_(None), ReminderRow.snoozed_until <= now),
        ]
        if unread_only:
            where.append(ReminderRow.read_at.is_(None))
        rows = await self._session.execute(
            select(ReminderRow, WorkTaskRow.title)
            .join(WorkTaskRow, WorkTaskRow.id == ReminderRow.task_id)
            .where(*where)
            .order_by(ReminderRow.created_at.desc(), ReminderRow.id)
            .limit(100)
        )
        return [await self._reminder(row, title) for row, title in rows.all()]

    async def mark_reminder(
        self,
        tenant_id: UUID,
        user_id: UUID,
        reminder_id: UUID,
        *,
        read_at: datetime | None,
        snoozed_until: datetime | None,
    ) -> Reminder | None:
        values: dict[str, Any] = {"snoozed_until": snoozed_until}
        if read_at is not None:
            values["read_at"] = read_at
        await self._session.execute(
            update(ReminderRow)
            .where(
                ReminderRow.id == reminder_id,
                ReminderRow.tenant_id == tenant_id,
                ReminderRow.user_id == user_id,
            )
            .values(**values)
        )
        found = (
            await self._session.execute(
                select(ReminderRow, WorkTaskRow.title)
                .join(WorkTaskRow, WorkTaskRow.id == ReminderRow.task_id)
                .where(ReminderRow.id == reminder_id, ReminderRow.user_id == user_id)
                .execution_options(populate_existing=True)
            )
        ).first()
        return await self._reminder(found[0], found[1]) if found is not None else None
