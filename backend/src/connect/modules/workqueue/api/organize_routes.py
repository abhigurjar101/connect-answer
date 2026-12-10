"""Organizing the work queue over HTTP: comments on notes, reasons per note type, "today"
counts, buckets, queues and shifts, the record of automatic hand-outs, settings and
reminders.

Reading needs `workqueue.see`; commenting and a person's own reminders need
`workqueue.change`; setting reasons, buckets, queues, shifts and settings is for owners
and administrators (checked by the service). A comment is never changed or deleted.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.workqueue.api.dependencies import WorkQueueClient, get_workqueue
from connect.modules.workqueue.api.permissions import CHANGE, SEE
from connect.modules.workqueue.application.organize import WorkOrganizer
from connect.modules.workqueue.domain.organize import (
    ASSIGN_RULE_LABELS,
    Assignment,
    NoteComment,
    Queue,
    Reminder,
    Shift,
    WorkSettings,
)
from connect.platform.common.errors import ServiceUnavailableError

router = APIRouter(prefix="/tenants/{tenant_id}/workqueue", tags=["workqueue"])

Client = Annotated[WorkQueueClient, Depends(get_workqueue)]


def _org(client: WorkQueueClient) -> WorkOrganizer:
    if client.organize is None:
        raise ServiceUnavailableError("organizing work is not configured")
    return client.organize


class WorkqueueCommentModel(BaseModel):
    id: UUID
    note_id: UUID
    text: str
    created_by: UUID
    created_at: datetime

    @classmethod
    def of(cls, c: NoteComment) -> WorkqueueCommentModel:
        return cls(
            id=c.id,
            note_id=c.note_id,
            text=c.text,
            created_by=c.created_by,
            created_at=c.created_at,
        )


class WorkqueueCommentBody(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class WorkqueueCommentsResponse(BaseModel):
    comments: list[WorkqueueCommentModel]
    """Oldest first."""


class WorkqueueReasonLinksResponse(BaseModel):
    links: dict[str, list[str]]
    """Note type code to the reason codes it offers. A type not named offers every reason."""


class WorkqueueReasonLinkBody(BaseModel):
    note_type: str = Field(min_length=1, max_length=40)
    reasons: list[str] = Field(default_factory=list, max_length=200)


class WorkqueueCountsResponse(BaseModel):
    due_today: int
    overdue: int
    open: int


class WorkqueueBucketsResponse(BaseModel):
    buckets: list[str]


class WorkqueuePersonBucketsModel(BaseModel):
    user_id: UUID
    buckets: list[str]


class WorkqueueAllBucketsResponse(BaseModel):
    people: list[WorkqueuePersonBucketsModel]


class WorkqueueBucketsBody(BaseModel):
    buckets: list[str] = Field(default_factory=list, max_length=50)


class WorkqueueSettingsModel(BaseModel):
    enforce_buckets: bool
    reminders_on: bool
    remind_hours_before: int = Field(ge=1, le=168)
    email_reminders: bool

    @classmethod
    def of(cls, s: WorkSettings) -> WorkqueueSettingsModel:
        return cls(
            enforce_buckets=s.enforce_buckets,
            reminders_on=s.reminders_on,
            remind_hours_before=s.remind_hours_before,
            email_reminders=s.email_reminders,
        )


class WorkqueueQueueModel(BaseModel):
    id: UUID
    key: str
    name: str
    rule: str
    rule_label: str
    manager_id: UUID | None
    active: bool
    on_shift_now: list[UUID]

    @classmethod
    def of(cls, q: Queue, on: tuple[UUID, ...]) -> WorkqueueQueueModel:
        return cls(
            id=q.id,
            key=q.key,
            name=q.name,
            rule=q.rule,
            rule_label=ASSIGN_RULE_LABELS.get(q.rule, q.rule),
            manager_id=q.manager_id,
            active=q.active,
            on_shift_now=list(on),
        )


class WorkqueueQueueBody(BaseModel):
    key: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    rule: str = "round_robin"
    manager_id: UUID | None = None
    active: bool = True


class WorkqueueQueuesResponse(BaseModel):
    queues: list[WorkqueueQueueModel]


class WorkqueueOrganizeShiftModel(BaseModel):
    id: UUID
    queue_id: UUID
    name: str
    days: list[int]
    starts: str
    ends: str
    time_zone: str
    branch_id: UUID | None
    members: list[UUID]
    active: bool

    @classmethod
    def of(cls, s: Shift) -> WorkqueueOrganizeShiftModel:
        return cls(
            id=s.id,
            queue_id=s.queue_id,
            name=s.name,
            days=list(s.days),
            starts=s.starts.strftime("%H:%M"),
            ends=s.ends.strftime("%H:%M"),
            time_zone=s.time_zone,
            branch_id=s.branch_id,
            members=list(s.members),
            active=s.active,
        )


class WorkqueueOrganizeShiftBody(BaseModel):
    queue_id: UUID
    name: str = Field(min_length=1, max_length=120)
    days: list[int] = Field(min_length=1, max_length=7)
    starts: str = Field(min_length=4, max_length=5)
    ends: str = Field(min_length=4, max_length=5)
    time_zone: str = Field(default="America/New_York", max_length=64)
    branch_id: UUID | None = None
    members: list[UUID] = Field(default_factory=list, max_length=200)
    active: bool = True


class WorkqueueOrganizeShiftsResponse(BaseModel):
    shifts: list[WorkqueueOrganizeShiftModel]


class WorkqueueAssignmentModel(BaseModel):
    id: UUID
    queue_key: str
    target_type: str
    target_id: UUID
    assigned_to: UUID | None
    rule: str
    reason: str
    at: datetime
    by: UUID | None

    @classmethod
    def of(cls, a: Assignment) -> WorkqueueAssignmentModel:
        return cls(
            id=a.id,
            queue_key=a.queue_key,
            target_type=a.target_type,
            target_id=a.target_id,
            assigned_to=a.assigned_to,
            rule=a.rule,
            reason=a.reason,
            at=a.at,
            by=a.by,
        )


class WorkqueueAssignmentsResponse(BaseModel):
    assignments: list[WorkqueueAssignmentModel]
    total: int


class WorkqueueReminderModel(BaseModel):
    id: UUID
    task_id: UUID
    kind: str
    due_on: str
    title: str
    created_at: datetime
    read_at: datetime | None
    snoozed_until: datetime | None

    @classmethod
    def of(cls, r: Reminder) -> WorkqueueReminderModel:
        return cls(
            id=r.id,
            task_id=r.task_id,
            kind=r.kind,
            due_on=r.due_on,
            title=r.title,
            created_at=r.created_at,
            read_at=r.read_at,
            snoozed_until=r.snoozed_until,
        )


class WorkqueueRemindersResponse(BaseModel):
    reminders: list[WorkqueueReminderModel]


class WorkqueueSnoozeBody(BaseModel):
    hours: int = Field(ge=1, le=72)


# ---- comments and reasons ------------------------------------------------------------


@router.get("/notes/{note_id}/comments", **SEE)
async def list_workqueue_note_comments(note_id: UUID, client: Client) -> WorkqueueCommentsResponse:
    found = await _org(client).comments(client.tenant_id, note_id)
    return WorkqueueCommentsResponse(comments=[WorkqueueCommentModel.of(c) for c in found])


@router.post("/notes/{note_id}/comments", **CHANGE)
async def add_workqueue_note_comment(
    note_id: UUID, body: WorkqueueCommentBody, client: Client
) -> WorkqueueCommentModel:
    """Add a comment. Comments are never changed or deleted."""
    comment = await _org(client).add_comment(client.tenant_id, client.user_id, note_id, body.text)
    return WorkqueueCommentModel.of(comment)


@router.get("/reason-links", **SEE)
async def list_workqueue_reason_links(client: Client) -> WorkqueueReasonLinksResponse:
    links = await _org(client).reason_links(client.tenant_id)
    return WorkqueueReasonLinksResponse(links={k: list(v) for k, v in links.items()})


@router.put("/reason-links", **CHANGE)
async def set_workqueue_reason_links(
    body: WorkqueueReasonLinkBody, client: Client
) -> WorkqueueReasonLinksResponse:
    """The reasons one note type offers (administrators). Empty: it offers every reason."""
    org = _org(client)
    await org.set_reason_links(client.tenant_id, client.user_id, body.note_type, body.reasons)
    links = await org.reason_links(client.tenant_id)
    return WorkqueueReasonLinksResponse(links={k: list(v) for k, v in links.items()})


# ---- counts and buckets ----------------------------------------------------------------


@router.get("/counts", **SEE)
async def get_workqueue_counts(client: Client) -> WorkqueueCountsResponse:
    """The person's open tasks due today, overdue, and open in all."""
    counts = await _org(client).counts(client.tenant_id, client.user_id)
    return WorkqueueCountsResponse(
        due_today=counts.due_today, overdue=counts.overdue, open=counts.open
    )


@router.get("/buckets/mine", **SEE)
async def get_my_workqueue_buckets(client: Client) -> WorkqueueBucketsResponse:
    found = await _org(client).buckets_of(client.tenant_id, client.user_id)
    return WorkqueueBucketsResponse(buckets=list(found))


@router.get("/buckets", **SEE)
async def list_workqueue_buckets(client: Client) -> WorkqueueAllBucketsResponse:
    found = await _org(client).all_buckets(client.tenant_id)
    return WorkqueueAllBucketsResponse(
        people=[WorkqueuePersonBucketsModel(user_id=u, buckets=list(b)) for u, b in found.items()]
    )


@router.put("/buckets/{user_id}", **CHANGE)
async def set_workqueue_buckets(
    user_id: UUID, body: WorkqueueBucketsBody, client: Client
) -> WorkqueueBucketsResponse:
    """Give a person their buckets (administrators)."""
    found = await _org(client).set_buckets(client.tenant_id, client.user_id, user_id, body.buckets)
    return WorkqueueBucketsResponse(buckets=list(found))


@router.get("/settings", **SEE)
async def get_workqueue_settings(client: Client) -> WorkqueueSettingsModel:
    return WorkqueueSettingsModel.of(await _org(client).settings(client.tenant_id))


@router.put("/settings", **CHANGE)
async def save_workqueue_settings(
    body: WorkqueueSettingsModel, client: Client
) -> WorkqueueSettingsModel:
    saved = await _org(client).save_settings(
        client.tenant_id,
        client.user_id,
        enforce_buckets=body.enforce_buckets,
        reminders_on=body.reminders_on,
        remind_hours_before=body.remind_hours_before,
        email_reminders=body.email_reminders,
    )
    return WorkqueueSettingsModel.of(saved)


# ---- queues and shifts -----------------------------------------------------------------


async def _queue_models(client: WorkQueueClient) -> WorkqueueQueuesResponse:
    org = _org(client)
    return WorkqueueQueuesResponse(
        queues=[
            WorkqueueQueueModel.of(q, await org.on_shift_now(client.tenant_id, q.id))
            for q in await org.queues(client.tenant_id)
        ]
    )


@router.get("/queues", **SEE)
async def list_workqueue_queues(client: Client) -> WorkqueueQueuesResponse:
    """Each queue, with who is on shift for it now."""
    return await _queue_models(client)


@router.post("/queues", **CHANGE)
async def add_workqueue_queue(body: WorkqueueQueueBody, client: Client) -> WorkqueueQueueModel:
    queue = await _org(client).save_queue(
        client.tenant_id,
        client.user_id,
        queue_id=None,
        key=body.key,
        name=body.name,
        rule=body.rule,
        manager_id=body.manager_id,
        active=body.active,
    )
    return WorkqueueQueueModel.of(queue, ())


@router.put("/queues/{queue_id}", **CHANGE)
async def change_workqueue_queue(
    queue_id: UUID, body: WorkqueueQueueBody, client: Client
) -> WorkqueueQueueModel:
    org = _org(client)
    queue = await org.save_queue(
        client.tenant_id,
        client.user_id,
        queue_id=queue_id,
        key=body.key,
        name=body.name,
        rule=body.rule,
        manager_id=body.manager_id,
        active=body.active,
    )
    return WorkqueueQueueModel.of(queue, await org.on_shift_now(client.tenant_id, queue.id))


@router.get("/shifts", **SEE)
async def list_workqueue_shifts(
    client: Client, queue_id: UUID | None = None
) -> WorkqueueOrganizeShiftsResponse:
    found = await _org(client).shifts(client.tenant_id, queue_id)
    return WorkqueueOrganizeShiftsResponse(
        shifts=[WorkqueueOrganizeShiftModel.of(s) for s in found]
    )


async def _save_shift(
    client: WorkQueueClient, shift_id: UUID | None, body: WorkqueueOrganizeShiftBody
) -> WorkqueueOrganizeShiftModel:
    shift = await _org(client).save_shift(
        client.tenant_id,
        client.user_id,
        shift_id=shift_id,
        queue_id=body.queue_id,
        name=body.name,
        days=body.days,
        starts=body.starts,
        ends=body.ends,
        time_zone=body.time_zone,
        branch_id=body.branch_id,
        members=body.members,
        active=body.active,
    )
    return WorkqueueOrganizeShiftModel.of(shift)


@router.post("/shifts", **CHANGE)
async def add_workqueue_shift(
    body: WorkqueueOrganizeShiftBody, client: Client
) -> WorkqueueOrganizeShiftModel:
    return await _save_shift(client, None, body)


@router.put("/shifts/{shift_id}", **CHANGE)
async def change_workqueue_shift(
    shift_id: UUID, body: WorkqueueOrganizeShiftBody, client: Client
) -> WorkqueueOrganizeShiftModel:
    return await _save_shift(client, shift_id, body)


@router.get("/assignments", **SEE)
async def list_workqueue_assignments(
    client: Client,
    queue_key: Annotated[str | None, Query(max_length=40)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
) -> WorkqueueAssignmentsResponse:
    """Every automatic hand-out, newest first, with the rule and why."""
    found, total = await _org(client).assignments(client.tenant_id, queue_key, limit, offset)
    return WorkqueueAssignmentsResponse(
        assignments=[WorkqueueAssignmentModel.of(a) for a in found], total=total
    )


# ---- reminders -------------------------------------------------------------------------


@router.get("/reminders", **SEE)
async def list_workqueue_reminders(
    client: Client, unread_only: bool = True
) -> WorkqueueRemindersResponse:
    """The person's own reminders of tasks due soon or overdue, newest first."""
    found = await _org(client).reminders(client.tenant_id, client.user_id, unread_only=unread_only)
    return WorkqueueRemindersResponse(reminders=[WorkqueueReminderModel.of(r) for r in found])


@router.post("/reminders/{reminder_id}/read", **CHANGE)
async def read_workqueue_reminder(reminder_id: UUID, client: Client) -> WorkqueueReminderModel:
    found = await _org(client).read_reminder(client.tenant_id, client.user_id, reminder_id)
    return WorkqueueReminderModel.of(found)


@router.post("/reminders/{reminder_id}/snooze", **CHANGE)
async def snooze_workqueue_reminder(
    reminder_id: UUID, body: WorkqueueSnoozeBody, client: Client
) -> WorkqueueReminderModel:
    found = await _org(client).snooze_reminder(
        client.tenant_id, client.user_id, reminder_id, body.hours
    )
    return WorkqueueReminderModel.of(found)
