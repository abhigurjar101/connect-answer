"""Automatic assignment by shift over HTTP (3 December 2026), under
`/workqueue/rotations`.

Looking at a queue's rotation, shifts and log needs `workqueue.see`; saving a shift,
starting and stopping need `workqueue.rotation.change` (owners and admins by default). The
queues are the ones the host wires (Intake's incoming faxes, `intake_fax`).
"""

from __future__ import annotations

from datetime import datetime, time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.workqueue.api.dependencies import WorkQueueClient, get_workqueue
from connect.modules.workqueue.api.permissions import ROTATION, SEE
from connect.modules.workqueue.domain.rotation import DEFAULT_TIME_ZONE, LogEntry, Rotation, Shift

router = APIRouter(prefix="/rotations")

Client = Annotated[WorkQueueClient, Depends(get_workqueue)]


class WorkqueueRotationQueueModel(BaseModel):
    key: str
    label: str


class WorkqueueRotationQueuesResponse(BaseModel):
    queues: list[WorkqueueRotationQueueModel]


class WorkqueueRotationModel(BaseModel):
    queue: str
    running: bool
    time_zone: str
    last_user_id: UUID | None
    started_at: datetime | None
    started_by: UUID | None
    stopped_at: datetime | None
    stopped_by: UUID | None

    @classmethod
    def of(cls, rotation: Rotation) -> WorkqueueRotationModel:
        return cls(
            queue=rotation.queue,
            running=rotation.running,
            time_zone=rotation.time_zone,
            last_user_id=rotation.last_user_id,
            started_at=rotation.started_at,
            started_by=rotation.started_by,
            stopped_at=rotation.stopped_at,
            stopped_by=rotation.stopped_by,
        )


class WorkqueueShiftModel(BaseModel):
    id: UUID
    user_id: UUID
    days: list[int]
    """1 is Monday, 7 is Sunday."""
    starts: time
    ends: time
    """Before `starts`: the shift runs past midnight."""
    active: bool
    updated_at: datetime | None
    updated_by: UUID | None

    @classmethod
    def of(cls, shift: Shift) -> WorkqueueShiftModel:
        return cls(
            id=shift.id,
            user_id=shift.user_id,
            days=list(shift.days),
            starts=shift.starts,
            ends=shift.ends,
            active=shift.active,
            updated_at=shift.updated_at,
            updated_by=shift.updated_by,
        )


class WorkqueueRotationResponse(BaseModel):
    rotation: WorkqueueRotationModel
    shifts: list[WorkqueueShiftModel]
    given: int = 0
    """On start: the waiting records given out."""
    taken_back: int = 0
    """On stop: the records left unassigned again."""


class WorkqueueShiftBody(BaseModel):
    user_id: UUID
    days: list[int] = Field(min_length=1, max_length=7)
    starts: time
    ends: time
    active: bool = True


class WorkqueueRotationStartBody(BaseModel):
    time_zone: str = Field(default=DEFAULT_TIME_ZONE, max_length=64)
    give_waiting: bool = False
    """Also give out, in turn, the open records nobody has now."""


class WorkqueueRotationStopBody(BaseModel):
    take_back: bool = False
    """Leave unassigned again the open records the rotation gave that are still with the
    person it gave them to. Otherwise everyone keeps what they have."""


class WorkqueueRotationLogModel(BaseModel):
    id: UUID
    action: str
    at: datetime
    by: UUID | None
    user_id: UUID | None
    record_id: UUID | None
    detail: str

    @classmethod
    def of(cls, entry: LogEntry) -> WorkqueueRotationLogModel:
        return cls(
            id=entry.id,
            action=entry.action,
            at=entry.at,
            by=entry.by,
            user_id=entry.user_id,
            record_id=entry.record_id,
            detail=entry.detail,
        )


class WorkqueueRotationLogResponse(BaseModel):
    entries: list[WorkqueueRotationLogModel]
    """Newest first."""


async def _state(
    client: WorkQueueClient, queue: str, *, given: int = 0, taken_back: int = 0
) -> WorkqueueRotationResponse:
    rotation = await client.rotations.status(client.tenant_id, queue)
    shifts = await client.rotations.shifts(client.tenant_id, queue)
    return WorkqueueRotationResponse(
        rotation=WorkqueueRotationModel.of(rotation),
        shifts=[WorkqueueShiftModel.of(shift) for shift in shifts],
        given=given,
        taken_back=taken_back,
    )


@router.get("", **SEE)
async def list_workqueue_rotation_queues(client: Client) -> WorkqueueRotationQueuesResponse:
    """The queues that take automatic assignment."""
    return WorkqueueRotationQueuesResponse(
        queues=[
            WorkqueueRotationQueueModel(key=key, label=label)
            for key, label in client.rotations.queues()
        ]
    )


@router.get("/{queue}", **SEE)
async def get_workqueue_rotation(queue: str, client: Client) -> WorkqueueRotationResponse:
    return await _state(client, queue)


@router.put("/{queue}/shifts", **ROTATION)
async def save_workqueue_shift(
    queue: str, body: WorkqueueShiftBody, client: Client
) -> WorkqueueRotationResponse:
    """One shift per person: saving again changes it; `active: false` takes the person off
    the rotation. Each save is logged."""
    await client.rotations.save_shift(
        client.tenant_id,
        client.user_id,
        queue,
        user_id=body.user_id,
        days=body.days,
        starts=body.starts,
        ends=body.ends,
        active=body.active,
    )
    return await _state(client, queue)


@router.post("/{queue}/start", **ROTATION)
async def start_workqueue_rotation(
    queue: str, body: WorkqueueRotationStartBody, client: Client
) -> WorkqueueRotationResponse:
    started = await client.rotations.start(
        client.tenant_id,
        client.user_id,
        queue,
        time_zone=body.time_zone,
        give_waiting=body.give_waiting,
    )
    return await _state(client, queue, given=started.given)


@router.post("/{queue}/stop", **ROTATION)
async def stop_workqueue_rotation(
    queue: str, body: WorkqueueRotationStopBody, client: Client
) -> WorkqueueRotationResponse:
    stopped = await client.rotations.stop(
        client.tenant_id, client.user_id, queue, take_back=body.take_back
    )
    return await _state(client, queue, taken_back=stopped.taken_back)


@router.get("/{queue}/log", **SEE)
async def list_workqueue_rotation_log(
    queue: str,
    client: Client,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> WorkqueueRotationLogResponse:
    """Started, stopped, each item given and taken back, and each shift saved."""
    entries = await client.rotations.log(client.tenant_id, queue, limit=limit)
    return WorkqueueRotationLogResponse(
        entries=[WorkqueueRotationLogModel.of(entry) for entry in entries]
    )
