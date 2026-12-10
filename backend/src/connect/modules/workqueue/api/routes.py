"""The work queue over HTTP: notes on a record, tasks, and "Needs you" items.

Looking, and marking an item seen, need `workqueue.see`; adding, correcting, pinning and
closing a note, and changing, assigning, completing, cancelling, reopening and closing need
`workqueue.change`. Giving a note, task or item to someone else is for administrators.
Every route names the organization in the path, the signed-in person must belong to it, and
a note, task or item of another organization is answered as not found. `legacy_id` is never
returned, and nothing is deleted. Intake's notes and "Needs you" routes keep their shapes
and reach the same records.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.workqueue.api.dependencies import WorkQueueClient, get_workqueue
from connect.modules.workqueue.api.permissions import CHANGE, SEE
from connect.modules.workqueue.api.rotation_routes import router as rotation_router
from connect.modules.workqueue.application.service import SeenItem
from connect.modules.workqueue.domain.work import (
    ON_EXPIRY_LABELS,
    Item,
    Note,
    Priority,
    Task,
    TaskEvent,
    TaskStatus,
)
from connect.platform.common.time import utcnow

router = APIRouter(prefix="/tenants/{tenant_id}/workqueue", tags=["workqueue"])

Client = Annotated[WorkQueueClient, Depends(get_workqueue)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
RecordType = Annotated[str, Query(min_length=2, max_length=40)]


class WorkItemChoiceModel(BaseModel):
    key: str
    label: str


class WorkNoteModel(BaseModel):
    id: UUID
    record_type: str
    record_id: UUID
    kind: str
    reason: str
    severity: str
    text: str
    state: str
    pinned: bool
    assigned_to: UUID | None
    needed_by: str
    created_by: UUID
    created_at: datetime
    updated_at: datetime | None
    closed_at: datetime | None
    closed_by: UUID | None
    source: str

    @classmethod
    def of(cls, note: Note) -> WorkNoteModel:
        return cls(
            id=note.id,
            record_type=note.record_type,
            record_id=note.record_id,
            kind=note.kind,
            reason=note.reason,
            severity=note.severity,
            text=note.text,
            state=note.state,
            pinned=note.pinned,
            assigned_to=note.assigned_to,
            needed_by=note.needed_by,
            created_by=note.created_by,
            created_at=note.created_at,
            updated_at=note.updated_at,
            closed_at=note.closed_at,
            closed_by=note.closed_by,
            source=note.source,
        )


class WorkNotesResponse(BaseModel):
    notes: list[WorkNoteModel]
    """Pinned first, then newest first."""
    total: int


class WorkNoteBody(BaseModel):
    record_type: str = Field(min_length=2, max_length=40)
    record_id: UUID
    text: str = Field(min_length=1, max_length=4000)
    kind: str = Field(default="", max_length=20)
    reason: str = Field(default="", max_length=20)
    severity: str = Field(default="", max_length=20)
    pinned: bool = False
    assigned_to: UUID | None = None
    """Who it is for: the person writing it, or (administrators) any of the organization's
    people. None: nobody in particular."""
    needed_by: str = Field(default="", max_length=10)
    """The date (year-month-day) it is needed by, or empty."""


class WorkNoteTextBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class WorkTaskModel(BaseModel):
    id: UUID
    title: str
    record_type: str
    record_id: UUID
    status: str
    assigned_to: UUID | None
    assigned_team_id: UUID | None
    """A team the task was given to; anyone in it may take it."""
    due_on: str
    priority: str
    overdue: bool
    """Open and due before today. Worked out, never stored."""
    created_by: UUID | None
    created_at: datetime
    updated_at: datetime
    done_at: datetime | None
    done_by: UUID | None
    source: str
    bucket: str = ""
    """The bucket it is in (`order_type:CPAP`, `queue:fax-intake`), or empty."""

    @classmethod
    def of(cls, task: Task, today: datetime) -> WorkTaskModel:
        return cls(
            id=task.id,
            title=task.title,
            record_type=task.record_type,
            record_id=task.record_id,
            status=task.status,
            assigned_to=task.assigned_to,
            assigned_team_id=task.assigned_team_id,
            due_on=task.due_on,
            priority=task.priority,
            overdue=task.overdue(today.date()),
            created_by=task.created_by,
            created_at=task.created_at,
            updated_at=task.updated_at,
            done_at=task.done_at,
            done_by=task.done_by,
            source=task.source,
            bucket=task.bucket,
        )


class WorkTasksResponse(BaseModel):
    tasks: list[WorkTaskModel]
    """Soonest due first; no due date last."""
    total: int


class WorkTaskBody(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    record_type: str = Field(min_length=2, max_length=40)
    record_id: UUID
    assigned_to: UUID | None = None
    assigned_team_id: UUID | None = None
    """Give it to a team: one you are in, or (administrators) any active team."""
    due_on: str = Field(default="", max_length=10)
    priority: Priority = "normal"
    bucket: str = Field(default="", max_length=120)
    """A bucket (`queue:<key>` hands it to someone on that queue's shift when unassigned)."""


class WorkTaskChangeBody(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    due_on: str = Field(default="", max_length=10)
    priority: Priority = "normal"


class WorkTaskAssignBody(BaseModel):
    assigned_to: UUID | None = None
    """None leaves the task unassigned."""


class WorkTaskTeamBody(BaseModel):
    team_id: UUID | None = None
    """None takes the team off the task."""


class WorkTaskReasonBody(BaseModel):
    reason: str = Field(default="", max_length=500)


class WorkTaskEventModel(BaseModel):
    at: datetime
    action: str
    by_user: UUID | None
    from_status: str | None
    to_status: str | None
    assigned_to: UUID | None
    reason: str

    @classmethod
    def of(cls, event: TaskEvent) -> WorkTaskEventModel:
        return cls(
            at=event.at,
            action=event.action,
            by_user=event.by_user,
            from_status=event.from_status,
            to_status=event.to_status,
            assigned_to=event.assigned_to,
            reason=event.reason,
        )


class WorkTaskHistoryResponse(BaseModel):
    events: list[WorkTaskEventModel]
    """Oldest first."""


class WorkItemModel(BaseModel):
    id: UUID
    kind: str
    record_type: str
    record_id: UUID
    summary: str
    raised_by: str
    raised_by_module: str
    severity: str
    state: str
    assigned_to: UUID | None
    opened_at: datetime
    closed_at: datetime | None
    closed_by: UUID | None
    resolution: str
    seen: bool
    """This person marked it seen."""
    actions: list[str]
    """What a person may do with it here: approve, reject, answer, review. Empty: it is
    only settled (closed here, or where its module asks for it)."""
    assigned_role: str
    assigned_team_id: UUID | None
    due_at: datetime | None
    overdue: bool
    expires_at: datetime | None
    on_expiry: str
    on_expiry_label: str
    expired_at: datetime | None
    response: str | None
    answer: str
    settles_here: bool
    """A person may close it on this screen (its module does not settle its own)."""
    choices: list[WorkItemChoiceModel] = Field(default_factory=list["WorkItemChoiceModel"])
    """The options an item that asks for an answer offers (key and label); answering with
    a key picks it. Empty: a free answer."""
    bucket: str = ""

    @classmethod
    def of(cls, seen: SeenItem, *, settles_here: bool = True) -> WorkItemModel:
        item = seen.item
        return cls(
            id=item.id,
            kind=item.kind,
            record_type=item.record_type,
            record_id=item.record_id,
            summary=item.summary,
            raised_by=item.raised_by,
            raised_by_module=item.raised_by_module,
            severity=item.severity,
            state=item.state,
            assigned_to=item.assigned_to,
            opened_at=item.opened_at,
            closed_at=item.closed_at,
            closed_by=item.closed_by,
            resolution=item.resolution,
            seen=seen.seen,
            actions=list(item.actions),
            assigned_role=item.assigned_role,
            assigned_team_id=item.assigned_team_id,
            due_at=item.due_at,
            overdue=item.overdue(utcnow()),
            expires_at=item.expires_at,
            on_expiry=item.on_expiry,
            on_expiry_label=ON_EXPIRY_LABELS[item.on_expiry],
            expired_at=item.expired_at,
            response=item.response,
            answer=item.answer,
            settles_here=settles_here,
            choices=_choices(item) if "answer" in item.actions else [],
            bucket=item.bucket,
        )


def _choices(item: Item) -> list[WorkItemChoiceModel]:
    found: list[WorkItemChoiceModel] = []
    for choice in item.details if isinstance(item.details, list) else []:
        if isinstance(choice, list) and len(choice) >= 2:  # pyright: ignore[reportUnknownArgumentType]
            key, label = str(choice[0]), str(choice[1])  # pyright: ignore[reportUnknownArgumentType]
            if key:
                found.append(WorkItemChoiceModel(key=key, label=label[:200]))
    return found


def _model(client: WorkQueueClient, seen: SeenItem) -> WorkItemModel:
    return WorkItemModel.of(seen, settles_here=client.work.settles_here(seen.item))


class WorkItemCountsModel(BaseModel):
    total: int
    by_kind: dict[str, int]
    by_severity: dict[str, int]
    by_raised_by: dict[str, int]
    """Open items by the AI employee, module or person that raised them."""


class WorkItemsResponse(BaseModel):
    items: list[WorkItemModel]
    """Open items, newest first."""
    total: int
    """How many fit the filters."""
    counts: WorkItemCountsModel
    """Every open item, by kind and by severity."""


class WorkItemCloseBody(BaseModel):
    resolution: str = Field(min_length=1, max_length=500)


# ---- notes -----------------------------------------------------------------------------


@router.get("/notes", **SEE)
async def list_work_notes(
    client: Client,
    record_type: RecordType,
    record_id: UUID,
    limit: Limit = 50,
    offset: Offset = 0,
) -> WorkNotesResponse:
    found, total = await client.work.notes_of(
        client.tenant_id, record_type, record_id, limit=limit, offset=offset
    )
    return WorkNotesResponse(notes=[WorkNoteModel.of(n) for n in found], total=total)


@router.post("/notes", **CHANGE)
async def add_work_note(body: WorkNoteBody, client: Client) -> WorkNoteModel:
    note = await client.work.add_note(
        client.tenant_id,
        client.user_id,
        record_type=body.record_type,
        record_id=body.record_id,
        text=body.text,
        kind=body.kind,
        reason=body.reason,
        severity=body.severity,
        pinned=body.pinned,
        assigned_to=body.assigned_to,
        needed_by=body.needed_by,
    )
    return WorkNoteModel.of(note)


@router.post("/notes/{note_id}/close", **CHANGE)
async def close_work_note(note_id: UUID, client: Client) -> WorkNoteModel:
    """What the note asked for is done. The note is kept; closing it again changes nothing."""
    return WorkNoteModel.of(await client.work.close_note(client.tenant_id, client.user_id, note_id))


@router.put("/notes/{note_id}", **CHANGE)
async def correct_work_note(note_id: UUID, body: WorkNoteTextBody, client: Client) -> WorkNoteModel:
    """The author corrects a note within 15 minutes of writing it."""
    note = await client.work.correct_note(client.tenant_id, client.user_id, note_id, body.text)
    return WorkNoteModel.of(note)


@router.post("/notes/{note_id}/pin", **CHANGE)
async def pin_work_note(note_id: UUID, client: Client) -> WorkNoteModel:
    return WorkNoteModel.of(await client.work.pin_note(client.tenant_id, note_id, True))


@router.post("/notes/{note_id}/unpin", **CHANGE)
async def unpin_work_note(note_id: UUID, client: Client) -> WorkNoteModel:
    return WorkNoteModel.of(await client.work.pin_note(client.tenant_id, note_id, False))


# ---- tasks -----------------------------------------------------------------------------


@router.get("/tasks", **SEE)
async def list_work_tasks(
    client: Client,
    view: Literal["all", "mine", "unassigned", "overdue", "teams"] = "all",
    record_type: Annotated[str | None, Query(min_length=2, max_length=40)] = None,
    record_id: UUID | None = None,
    status: TaskStatus | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
    my_buckets: bool = False,
    due_today: bool = False,
) -> WorkTasksResponse:
    """Mine, unassigned, overdue, my teams' or all, by record. `my_buckets`: only the
    person's buckets. `due_today`: only open tasks due today."""
    found, total = await client.work.tasks(
        client.tenant_id,
        client.user_id,
        view=view,
        record_type=record_type,
        record_id=record_id,
        status=status,
        limit=limit,
        offset=offset,
        my_buckets=my_buckets,
        due_today=due_today,
    )
    today = client.work.now()
    return WorkTasksResponse(tasks=[WorkTaskModel.of(t, today) for t in found], total=total)


@router.post("/tasks", **CHANGE)
async def add_work_task(body: WorkTaskBody, client: Client) -> WorkTaskModel:
    task = await client.work.add_task(
        client.tenant_id,
        client.user_id,
        title=body.title,
        record_type=body.record_type,
        record_id=body.record_id,
        assigned_to=body.assigned_to,
        due_on=body.due_on,
        priority=body.priority,
        assigned_team_id=body.assigned_team_id,
        bucket=body.bucket,
    )
    return WorkTaskModel.of(task, client.work.now())


@router.put("/tasks/{task_id}", **CHANGE)
async def change_work_task(
    task_id: UUID, body: WorkTaskChangeBody, client: Client
) -> WorkTaskModel:
    task = await client.work.change_task(
        client.tenant_id,
        client.user_id,
        task_id,
        title=body.title,
        due_on=body.due_on,
        priority=body.priority,
    )
    return WorkTaskModel.of(task, client.work.now())


@router.post("/tasks/{task_id}/assign", **CHANGE)
async def assign_work_task(
    task_id: UUID, body: WorkTaskAssignBody, client: Client
) -> WorkTaskModel:
    """Take the task, leave it unassigned, or (administrators) give it to someone."""
    task = await client.work.assign_task(
        client.tenant_id, client.user_id, task_id, body.assigned_to
    )
    return WorkTaskModel.of(task, client.work.now())


@router.post("/tasks/{task_id}/team", **CHANGE)
async def give_work_task_to_team(
    task_id: UUID, body: WorkTaskTeamBody, client: Client
) -> WorkTaskModel:
    """Give the task to a team (anyone in it may take it), or take the team off it."""
    task = await client.work.give_task_to_team(
        client.tenant_id, client.user_id, task_id, body.team_id
    )
    return WorkTaskModel.of(task, client.work.now())


@router.post("/tasks/{task_id}/complete", **CHANGE)
async def complete_work_task(task_id: UUID, client: Client) -> WorkTaskModel:
    task = await client.work.move_task(client.tenant_id, client.user_id, task_id, "done")
    return WorkTaskModel.of(task, client.work.now())


@router.post("/tasks/{task_id}/cancel", **CHANGE)
async def cancel_work_task(
    task_id: UUID, body: WorkTaskReasonBody, client: Client
) -> WorkTaskModel:
    task = await client.work.move_task(
        client.tenant_id, client.user_id, task_id, "cancelled", reason=body.reason
    )
    return WorkTaskModel.of(task, client.work.now())


@router.post("/tasks/{task_id}/reopen", **CHANGE)
async def reopen_work_task(
    task_id: UUID, body: WorkTaskReasonBody, client: Client
) -> WorkTaskModel:
    task = await client.work.move_task(
        client.tenant_id, client.user_id, task_id, "open", reason=body.reason
    )
    return WorkTaskModel.of(task, client.work.now())


@router.get("/tasks/{task_id}/history", **SEE)
async def get_work_task_history(task_id: UUID, client: Client) -> WorkTaskHistoryResponse:
    events = await client.work.task_history(client.tenant_id, task_id)
    return WorkTaskHistoryResponse(events=[WorkTaskEventModel.of(e) for e in events])


# ---- "Needs you" items -------------------------------------------------------------------


@router.get("/items", **SEE)
async def list_work_items(
    client: Client,
    kind: Annotated[str, Query(max_length=40)] = "",
    severity: Annotated[str, Query(max_length=20)] = "",
    limit: Limit = 50,
    offset: Offset = 0,
    view: Literal["all", "mine"] = "all",
    raised_by: Annotated[str, Query(max_length=64)] = "",
    my_buckets: bool = False,
) -> WorkItemsResponse:
    """One inbox across every AI employee and module. `mine`: the items given to this
    person, their role or one of their teams. `raised_by`: one employee's items."""
    found, total, counts = await client.work.open_items(
        client.tenant_id,
        client.user_id,
        kind=kind,
        severity=severity,
        limit=limit,
        offset=offset,
        view=view,
        raised_by=raised_by,
        my_buckets=my_buckets,
    )
    return WorkItemsResponse(
        items=[_model(client, item) for item in found],
        total=total,
        counts=WorkItemCountsModel(
            total=counts.total,
            by_kind=dict(counts.by_kind),
            by_severity=dict(counts.by_severity),
            by_raised_by=dict(counts.by_raised_by),
        ),
    )


@router.post("/items/{item_id}/close", **CHANGE)
async def close_work_item(item_id: UUID, body: WorkItemCloseBody, client: Client) -> WorkItemModel:
    """Settle an item directly. An item whose module settles its own is refused (409)."""
    item = await client.work.close_item(client.tenant_id, client.user_id, item_id, body.resolution)
    return _model(client, SeenItem(item, True))


class WorkItemAssignBody(BaseModel):
    assigned_to: UUID | None = None
    """None leaves the item unassigned."""


@router.post("/items/{item_id}/assign", **CHANGE)
async def assign_work_item(
    item_id: UUID, body: WorkItemAssignBody, client: Client
) -> WorkItemModel:
    """Take an open item, leave it unassigned, or (administrators) give it to someone. It is
    still settled where its module asks for it."""
    return _model(
        client,
        await client.work.assign_item(client.tenant_id, client.user_id, item_id, body.assigned_to),
    )


class WorkItemRespondBody(BaseModel):
    action: Literal["approve", "reject", "answer", "review"]
    answer: str = Field(default="", max_length=2000)
    """The answer, or why it is rejected; a note for the others."""


@router.post("/items/{item_id}/respond", **CHANGE)
async def respond_to_work_item(
    item_id: UUID, body: WorkItemRespondBody, client: Client
) -> WorkItemModel:
    """Approve, reject, answer or review an item, as it asks. The module that raised it is
    told and goes on. An item for someone else is refused (403) unless you administer."""
    return _model(
        client,
        await client.work.respond_item(
            client.tenant_id, client.user_id, item_id, body.action, body.answer
        ),
    )


@router.post("/items/{item_id}/seen", **SEE)
async def mark_work_item_seen(item_id: UUID, client: Client) -> WorkItemModel:
    return _model(
        client, await client.work.mark_item_seen(client.tenant_id, client.user_id, item_id)
    )


# Automatic assignment by shift, under `/workqueue/rotations` (3 December 2026).
router.include_router(rotation_router)
