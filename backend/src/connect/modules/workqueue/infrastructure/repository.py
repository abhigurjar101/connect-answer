"""Notes, tasks, "Needs you" items and seen marks in the tenant's database.

Moved from Intake's store in wave 1, step 9. A note's text and an item's details are
sealed, still bound to "intake_notes" and "intake_items", where they were first written, so
every row written before the move opens unchanged.
"""

from __future__ import annotations

import builtins
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.workqueue.domain.work import (
    ITEM_ACTIONS,
    Audience,
    Item,
    ItemCounts,
    ItemState,
    Note,
    Source,
    Task,
    TaskAction,
    TaskEvent,
    TaskStatus,
    action_of,
    on_expiry_of,
    priority_of,
    severity_of,
)
from connect.modules.workqueue.infrastructure.models import (
    WorkItemRow,
    WorkNoteRow,
    WorkSeenRow,
    WorkTaskEventRow,
    WorkTaskRow,
)
from connect.platform.common.time import utcnow
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

_NOTES_SEALED_AT = "intake_notes"
_ITEMS_SEALED_AT = "intake_items"
"""Where notes and items were first sealed. Kept so that every row written before the move
opens."""

_STATES: dict[str, ItemState] = {"open": "open", "resolved": "resolved", "withdrawn": "withdrawn"}
_TASK_STATUSES: dict[str, TaskStatus] = {"open": "open", "done": "done", "cancelled": "cancelled"}
_ACTIONS: tuple[TaskAction, ...] = ("added", "changed", "assigned", "done", "cancelled", "reopened")


def _source(value: str) -> Source:
    for source in (
        "intake",
        "orders",
        "scheduling",
        "inventory",
        "billing",
        "resupply",
        "compliance",
        "crm",
        "payables",
        "integrations",
        "coverage",
        "portal",
        "legacy",
    ):
        if source == value:
            return source
    return "person"


def _note(row: WorkNoteRow, cipher: FieldCipher) -> Note:
    return Note(
        id=row.id,
        tenant_id=row.tenant_id,
        record_type=row.record_type,
        record_id=row.record_id,
        kind=row.kind,
        reason=row.reason,
        severity=row.severity,
        text=cipher.open(bytes(row.text_sealed), place(_NOTES_SEALED_AT, "text", row.id)),
        created_by=row.created_by,
        created_at=row.created_at,
        state="closed" if row.state == "closed" else "open",
        assigned_to=row.assigned_to,
        needed_by=row.needed_by,
        closed_at=row.closed_at,
        closed_by=row.closed_by,
        pinned=row.pinned,
        updated_at=row.updated_at,
        source=_source(row.source),
        legacy_id=row.legacy_id,
    )


def _item(row: WorkItemRow, cipher: FieldCipher) -> Item:
    return Item(
        id=row.id,
        tenant_id=row.tenant_id,
        kind=row.kind,
        record_type=row.record_type,
        record_id=row.record_id,
        summary=row.summary,
        raised_by=row.raised_by,
        raised_by_module=row.raised_by_module,
        opened_at=row.opened_at,
        step=row.step,
        severity=severity_of(row.severity),
        details=json.loads(
            cipher.open(bytes(row.details_sealed), place(_ITEMS_SEALED_AT, "choices", row.id))
        ),
        state=_STATES.get(row.state, "open"),
        assigned_to=row.assigned_to,
        closed_at=row.closed_at,
        closed_by=row.closed_by,
        resolution=row.resolution,
        source=_source(row.source),
        legacy_id=row.legacy_id,
        actions=tuple(a for a in ITEM_ACTIONS if a in (row.actions or ())),
        assigned_role=row.assigned_role,
        assigned_team_id=row.assigned_team_id,
        due_at=row.due_at,
        expires_at=row.expires_at,
        on_expiry=on_expiry_of(row.on_expiry),
        expired_at=row.expired_at,
        response=action_of(row.response),
        answer=cipher.open(bytes(row.answer_sealed), place(_ITEMS_SEALED_AT, "answer", row.id))
        if row.answer_sealed
        else "",
        bucket=row.bucket,
    )


def _seal_answer(cipher: FieldCipher, item: Item) -> bytes | None:
    if not item.answer:
        return None
    return cipher.seal(item.answer, place(_ITEMS_SEALED_AT, "answer", item.id))


def _task(row: WorkTaskRow) -> Task:
    return Task(
        id=row.id,
        tenant_id=row.tenant_id,
        title=row.title,
        record_type=row.record_type,
        record_id=row.record_id,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
        status=_TASK_STATUSES.get(row.status, "open"),
        assigned_to=row.assigned_to,
        due_on=row.due_on,
        priority=priority_of(row.priority),
        done_at=row.done_at,
        done_by=row.done_by,
        source=_source(row.source),
        legacy_id=row.legacy_id,
        assigned_team_id=row.assigned_team_id,
        bucket=row.bucket,
    )


def _task_values(task: Task) -> dict[str, Any]:
    return {
        "tenant_id": task.tenant_id,
        "title": task.title,
        "record_type": task.record_type,
        "record_id": task.record_id,
        "status": task.status,
        "assigned_to": task.assigned_to,
        "due_on": task.due_on,
        "priority": task.priority,
        "created_by": task.created_by,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "done_at": task.done_at,
        "done_by": task.done_by,
        "source": task.source,
        "legacy_id": task.legacy_id,
        "assigned_team_id": task.assigned_team_id,
        "bucket": task.bucket,
    }


def _action(value: str) -> TaskAction:
    for action in _ACTIONS:
        if action == value:
            return action
    return "changed"


def _event(row: WorkTaskEventRow) -> TaskEvent:
    return TaskEvent(
        id=row.id,
        tenant_id=row.tenant_id,
        task_id=row.task_id,
        at=row.at,
        action=_action(row.action),
        by_user=row.by_user,
        from_status=_TASK_STATUSES.get(row.from_status or ""),
        to_status=_TASK_STATUSES.get(row.to_status or ""),
        assigned_to=row.assigned_to,
        reason=row.reason,
    )


def _in_buckets(row: Any, buckets: tuple[str, ...]) -> Any:
    """In one of the buckets: by its own tag, or by its record type (`record:order`)."""
    records = [b.removeprefix("record:") for b in buckets if b.startswith("record:")]
    return or_(row.bucket.in_(list(buckets) or [""]), row.record_type.in_(records or [""]))


class SqlWorkStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _cipher(self) -> FieldCipher:
        return await field_cipher(self._session)

    # ---- notes ----------------------------------------------------------------------

    async def add_note(self, note: Note) -> None:
        cipher = await self._cipher()
        self._session.add(
            WorkNoteRow(
                id=note.id,
                tenant_id=note.tenant_id,
                record_type=note.record_type,
                record_id=note.record_id,
                kind=note.kind,
                reason=note.reason,
                severity=note.severity,
                text_sealed=cipher.seal(note.text, place(_NOTES_SEALED_AT, "text", note.id)),
                state=note.state,
                assigned_to=note.assigned_to,
                needed_by=note.needed_by,
                pinned=note.pinned,
                created_by=note.created_by,
                created_at=note.created_at,
                updated_at=note.updated_at,
                closed_at=note.closed_at,
                closed_by=note.closed_by,
                source=note.source,
                legacy_id=note.legacy_id,
            )
        )
        await self._session.flush()

    async def get_note(self, tenant_id: UUID, note_id: UUID) -> Note | None:
        row = await self._session.scalar(
            select(WorkNoteRow)
            .where(WorkNoteRow.id == note_id, WorkNoteRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _note(row, await self._cipher()) if row is not None else None

    async def save_note(self, note: Note) -> None:
        cipher = await self._cipher()
        await self._session.execute(
            update(WorkNoteRow)
            .where(WorkNoteRow.id == note.id, WorkNoteRow.tenant_id == note.tenant_id)
            .values(
                state=note.state,
                assigned_to=note.assigned_to,
                needed_by=note.needed_by,
                closed_at=note.closed_at,
                closed_by=note.closed_by,
                pinned=note.pinned,
                updated_at=note.updated_at,
                text_sealed=cipher.seal(note.text, place(_NOTES_SEALED_AT, "text", note.id)),
            )
        )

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
        where: list[Any] = [WorkNoteRow.tenant_id == tenant_id]
        if record_type is not None:
            where.append(WorkNoteRow.record_type == record_type)
        if record_id is not None:
            where.append(WorkNoteRow.record_id == record_id)
        if open_only:
            where.append(WorkNoteRow.state == "open")
        total = await self._session.scalar(
            select(func.count()).select_from(WorkNoteRow).where(*where)
        )
        rows = await self._session.scalars(
            select(WorkNoteRow)
            .where(*where)
            .order_by(WorkNoteRow.pinned.desc(), WorkNoteRow.created_at.desc(), WorkNoteRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        cipher = await self._cipher()
        return [_note(row, cipher) for row in rows], int(total or 0)

    async def latest_notes(
        self, tenant_id: UUID, record_type: str, record_ids: Sequence[UUID]
    ) -> dict[UUID, Note]:
        """The newest note of each record, for a grid's "Last Comment" column."""
        if not record_ids:
            return {}
        rows = await self._session.scalars(
            select(WorkNoteRow)
            .where(
                WorkNoteRow.tenant_id == tenant_id,
                WorkNoteRow.record_type == record_type,
                WorkNoteRow.record_id.in_(list(record_ids)),
            )
            .order_by(WorkNoteRow.record_id, WorkNoteRow.created_at.desc(), WorkNoteRow.id)
            .distinct(WorkNoteRow.record_id)
        )
        cipher = await self._cipher()
        return {row.record_id: _note(row, cipher) for row in rows}

    # ---- tasks ----------------------------------------------------------------------

    async def add_task(self, task: Task) -> None:
        self._session.add(WorkTaskRow(id=task.id, **_task_values(task)))
        await self._session.flush()

    async def get_task(self, tenant_id: UUID, task_id: UUID) -> Task | None:
        row = await self._session.scalar(
            select(WorkTaskRow)
            .where(WorkTaskRow.id == task_id, WorkTaskRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _task(row) if row is not None else None

    async def lock_task(self, tenant_id: UUID, task_id: UUID) -> Task | None:
        row = await self._session.scalar(
            select(WorkTaskRow)
            .where(WorkTaskRow.id == task_id, WorkTaskRow.tenant_id == tenant_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _task(row) if row is not None else None

    async def save_task(self, task: Task) -> None:
        await self._session.execute(
            update(WorkTaskRow)
            .where(WorkTaskRow.id == task.id, WorkTaskRow.tenant_id == task.tenant_id)
            .values(**_task_values(task))
        )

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
        where: list[Any] = [WorkTaskRow.tenant_id == tenant_id]
        if buckets is not None:
            where.append(_in_buckets(WorkTaskRow, buckets))
        if assigned_to is not None:
            where.append(WorkTaskRow.assigned_to == assigned_to)
        if team_ids is not None:
            where.append(WorkTaskRow.assigned_team_id.in_(list(team_ids)))
        if unassigned:
            where.append(WorkTaskRow.assigned_to.is_(None))
        if due_before is not None:
            where.extend((WorkTaskRow.due_on != "", WorkTaskRow.due_on < due_before))
        if record_type is not None:
            where.append(WorkTaskRow.record_type == record_type)
        if record_id is not None:
            where.append(WorkTaskRow.record_id == record_id)
        if status is not None:
            where.append(WorkTaskRow.status == status)
        total = await self._session.scalar(
            select(func.count()).select_from(WorkTaskRow).where(*where)
        )
        rows = await self._session.scalars(
            select(WorkTaskRow)
            .where(*where)
            .order_by(
                (WorkTaskRow.due_on == "").asc(),
                WorkTaskRow.due_on,
                WorkTaskRow.created_at,
                WorkTaskRow.id,
            )
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_task(row) for row in rows], int(total or 0)

    async def add_task_event(self, event: TaskEvent) -> None:
        self._session.add(
            WorkTaskEventRow(
                id=event.id,
                tenant_id=event.tenant_id,
                task_id=event.task_id,
                at=event.at,
                action=event.action,
                by_user=event.by_user,
                from_status=event.from_status,
                to_status=event.to_status,
                assigned_to=event.assigned_to,
                reason=event.reason,
            )
        )
        await self._session.flush()

    async def task_events(self, tenant_id: UUID, task_id: UUID) -> builtins.list[TaskEvent]:
        rows = await self._session.scalars(
            select(WorkTaskEventRow)
            .where(WorkTaskEventRow.tenant_id == tenant_id, WorkTaskEventRow.task_id == task_id)
            .order_by(WorkTaskEventRow.at, WorkTaskEventRow.id)
        )
        return [_event(row) for row in rows]

    # ---- items ----------------------------------------------------------------------

    async def add_item(self, item: Item) -> None:
        cipher = await self._cipher()
        self._session.add(
            WorkItemRow(
                id=item.id,
                tenant_id=item.tenant_id,
                kind=item.kind,
                record_type=item.record_type,
                record_id=item.record_id,
                raised_by=item.raised_by,
                raised_by_module=item.raised_by_module,
                step=item.step,
                summary=item.summary,
                severity=item.severity,
                details_sealed=cipher.seal(
                    json.dumps(item.details), place(_ITEMS_SEALED_AT, "choices", item.id)
                ),
                state=item.state,
                assigned_to=item.assigned_to,
                opened_at=item.opened_at,
                closed_at=item.closed_at,
                closed_by=item.closed_by,
                resolution=item.resolution,
                source=item.source,
                legacy_id=item.legacy_id,
                actions=list(item.actions),
                assigned_role=item.assigned_role,
                assigned_team_id=item.assigned_team_id,
                due_at=item.due_at,
                expires_at=item.expires_at,
                on_expiry=item.on_expiry,
                expired_at=item.expired_at,
                response=item.response,
                answer_sealed=_seal_answer(cipher, item),
                bucket=item.bucket,
            )
        )
        await self._session.flush()

    async def get_item(self, tenant_id: UUID, item_id: UUID) -> Item | None:
        row = await self._session.scalar(
            select(WorkItemRow)
            .where(WorkItemRow.id == item_id, WorkItemRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _item(row, await self._cipher()) if row is not None else None

    async def save_item(self, item: Item) -> None:
        cipher = await self._cipher()
        await self._session.execute(
            update(WorkItemRow)
            .where(WorkItemRow.id == item.id, WorkItemRow.tenant_id == item.tenant_id)
            .values(
                state=item.state,
                assigned_to=item.assigned_to,
                closed_at=item.closed_at,
                closed_by=item.closed_by,
                resolution=item.resolution,
                severity=item.severity,
                expired_at=item.expired_at,
                response=item.response,
                answer_sealed=_seal_answer(cipher, item),
            )
        )

    async def lapsed_items(self, tenant_id: UUID, now: datetime, limit: int) -> builtins.list[Item]:
        rows = await self._session.scalars(
            select(WorkItemRow)
            .where(
                WorkItemRow.tenant_id == tenant_id,
                WorkItemRow.state == "open",
                WorkItemRow.expired_at.is_(None),
                WorkItemRow.expires_at <= now,
            )
            .order_by(WorkItemRow.expires_at, WorkItemRow.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        cipher = await self._cipher()
        return [_item(row, cipher) for row in rows]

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
        where: list[Any] = [WorkItemRow.tenant_id == tenant_id]
        if buckets is not None:
            where.append(_in_buckets(WorkItemRow, buckets))
        if raised_by:
            where.append(WorkItemRow.raised_by == raised_by)
        if audience is not None:
            given = [WorkItemRow.assigned_to == audience.user_id]
            if audience.role:
                given.append(WorkItemRow.assigned_role == audience.role)
            if audience.teams:
                given.append(WorkItemRow.assigned_team_id.in_(list(audience.teams)))
            where.append(or_(*given))
        if open_only:
            where.append(WorkItemRow.state == "open")
        if module is not None:
            where.append(WorkItemRow.raised_by_module == module)
        if record_type is not None:
            where.append(WorkItemRow.record_type == record_type)
        if record_id is not None:
            where.append(WorkItemRow.record_id == record_id)
        if kind:
            where.append(WorkItemRow.kind == kind)
        if severity:
            where.append(WorkItemRow.severity == severity)
        total = await self._session.scalar(
            select(func.count()).select_from(WorkItemRow).where(*where)
        )
        when = WorkItemRow.opened_at.desc() if newest_first else WorkItemRow.opened_at
        rows = await self._session.scalars(
            select(WorkItemRow)
            .where(*where)
            .order_by(when, WorkItemRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        cipher = await self._cipher()
        return [_item(row, cipher) for row in rows], int(total or 0)

    async def item_counts(self, tenant_id: UUID) -> ItemCounts:
        rows = (
            await self._session.execute(
                select(WorkItemRow.kind, WorkItemRow.severity, WorkItemRow.raised_by, func.count())
                .where(WorkItemRow.tenant_id == tenant_id, WorkItemRow.state == "open")
                .group_by(WorkItemRow.kind, WorkItemRow.severity, WorkItemRow.raised_by)
            )
        ).all()
        by_kind: dict[str, int] = {}
        by_severity: dict[str, int] = {}
        by_raised_by: dict[str, int] = {}
        for kind, severity, raised_by, count in rows:
            by_kind[str(kind)] = by_kind.get(str(kind), 0) + int(count)
            by_severity[str(severity)] = by_severity.get(str(severity), 0) + int(count)
            raiser = str(raised_by or "")
            by_raised_by[raiser] = by_raised_by.get(raiser, 0) + int(count)
        return ItemCounts(sum(by_kind.values()), by_kind, by_severity, by_raised_by)

    # ---- seen -----------------------------------------------------------------------

    async def seen(self, tenant_id: UUID, keys: Sequence[str]) -> builtins.set[str]:
        if not keys:
            return set()
        rows = await self._session.scalars(
            select(WorkSeenRow.key).where(
                WorkSeenRow.tenant_id == tenant_id, WorkSeenRow.key.in_(list(keys))
            )
        )
        return {str(key) for key in rows}

    async def mark_seen(
        self,
        tenant_id: UUID,
        keys: Sequence[str],
        record_type: str,
        record_id: UUID,
        by: UUID | None,
    ) -> None:
        if not keys:
            return
        now = utcnow()
        await self._session.execute(
            insert(WorkSeenRow)
            .values(
                [
                    {
                        "tenant_id": tenant_id,
                        "key": key,
                        "record_type": record_type,
                        "record_id": record_id,
                        "seen_at": now,
                        "seen_by": by,
                        "source": "person" if by is not None else "intake",
                    }
                    for key in keys
                ]
            )
            .on_conflict_do_nothing()
        )

    # ---- merges ---------------------------------------------------------------------

    async def repoint(self, tenant_id: UUID, record_type: str, from_id: UUID, to_id: UUID) -> None:
        for row in cast(Sequence[Any], (WorkNoteRow, WorkTaskRow, WorkItemRow)):
            await self._session.execute(
                update(row)
                .where(
                    row.tenant_id == tenant_id,
                    row.record_type == record_type,
                    row.record_id == from_id,
                )
                .values(record_id=to_id)
            )
