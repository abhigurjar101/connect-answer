"""Scheduling over HTTP: resources, working hours, holidays and time off, appointment types,
free slots, appointments and their history, and the reminder settings.

Looking needs `scheduling.see`; booking, moving, rescheduling and cancelling need
`scheduling.change`; resources, hours, blocks, types and settings need
`scheduling.settings.change`. Repeating series of hours, one-day changes and yearly
holidays are settings; giving an appointment to another resource is a change. Every route
names the organization in the path, the
signed-in person must belong to it, and a record of another organization is answered as
not found. `legacy_id` is never returned and nothing is deleted. A time without a zone is
read in the branch's time zone; every time is answered in UTC with the local window
beside it.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.scheduling.api.dependencies import SchedulingClient, get_scheduling
from connect.modules.scheduling.api.permissions import CHANGE, SEE, SETTINGS
from connect.modules.scheduling.application.holidays import HolidayInput
from connect.modules.scheduling.domain.appointments import (
    Appointment,
    Booker,
    BookingDraft,
    Move,
    Status,
)
from connect.modules.scheduling.domain.calendar import (
    ORDER_EVENTS,
    AppointmentType,
    Block,
    BlockKind,
    HoursException,
    HoursOwner,
    HoursRule,
    Interval,
    Load,
    Mode,
    Resource,
    ResourceKind,
    Settings,
    Slot,
    clock,
    zone,
)
from connect.modules.scheduling.domain.holidays import OBSERVED_LABELS, HolidayRule, observed_on

router = APIRouter(prefix="/tenants/{tenant_id}/scheduling", tags=["scheduling"])

Client = Annotated[SchedulingClient, Depends(get_scheduling)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]


def _person(client: SchedulingClient) -> Booker:
    return Booker(origin="person", user_id=client.user_id)


# ---- resources ---------------------------------------------------------------------------


class SchedulingResourceModel(BaseModel):
    id: UUID
    name: str
    kind: str
    branch_id: UUID | None
    capacity: int
    user_id: UUID | None
    active: bool
    created_at: datetime
    updated_at: datetime
    source: str
    feed_ref: str
    """The driver's id in the outside route feed ("" none)."""
    vehicle_id: UUID | None = None
    """For a person: the vehicle resource (the truck) they drive."""

    @classmethod
    def of(cls, resource: Resource) -> SchedulingResourceModel:
        return cls(
            id=resource.id,
            name=resource.name,
            kind=resource.kind,
            branch_id=resource.branch_id,
            capacity=resource.capacity,
            user_id=resource.user_id,
            active=resource.active,
            created_at=resource.created_at,
            updated_at=resource.updated_at,
            source=resource.source,
            feed_ref=resource.feed_ref,
            vehicle_id=resource.vehicle_id,
        )


class SchedulingResourcesResponse(BaseModel):
    resources: list[SchedulingResourceModel]
    """By name."""
    total: int


class SchedulingResourceBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: ResourceKind
    branch_id: UUID | None = None
    capacity: int = Field(default=1, ge=1, le=100)
    user_id: UUID | None = None
    feed_ref: str = Field(default="", max_length=60)
    vehicle_id: UUID | None = None
    """For a person: the vehicle resource (the truck) they drive."""


class SchedulingResourceChangeBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    branch_id: UUID | None = None
    capacity: int = Field(default=1, ge=1, le=100)
    user_id: UUID | None = None
    feed_ref: str | None = Field(default=None, max_length=60)
    """None keeps it."""
    vehicle_id: UUID | None = None
    """For a person: the vehicle resource (the truck) they drive. None: none."""


@router.get("/resources", **SEE)
async def list_scheduling_resources(
    client: Client,
    branch_id: UUID | None = None,
    kind: ResourceKind | None = None,
    include_inactive: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
) -> SchedulingResourcesResponse:
    found, total = await client.scheduling.resources(
        client.tenant_id,
        branch_id=branch_id,
        kind=kind,
        active_only=not include_inactive,
        limit=limit,
        offset=offset,
    )
    return SchedulingResourcesResponse(
        resources=[SchedulingResourceModel.of(r) for r in found], total=total
    )


@router.post("/resources", **SETTINGS)
async def add_scheduling_resource(
    body: SchedulingResourceBody, client: Client
) -> SchedulingResourceModel:
    resource = await client.scheduling.add_resource(
        client.tenant_id,
        name=body.name,
        kind=body.kind,
        branch_id=body.branch_id,
        capacity=body.capacity,
        user_id=body.user_id,
        feed_ref=body.feed_ref,
        vehicle_id=body.vehicle_id,
    )
    return SchedulingResourceModel.of(resource)


@router.get("/resources/{resource_id}", **SEE)
async def get_scheduling_resource(resource_id: UUID, client: Client) -> SchedulingResourceModel:
    return SchedulingResourceModel.of(
        await client.scheduling.resource(client.tenant_id, resource_id)
    )


@router.put("/resources/{resource_id}", **SETTINGS)
async def change_scheduling_resource(
    resource_id: UUID, body: SchedulingResourceChangeBody, client: Client
) -> SchedulingResourceModel:
    resource = await client.scheduling.change_resource(
        client.tenant_id,
        resource_id,
        name=body.name,
        branch_id=body.branch_id,
        capacity=body.capacity,
        user_id=body.user_id,
        feed_ref=body.feed_ref,
        vehicle_id=body.vehicle_id,
    )
    return SchedulingResourceModel.of(resource)


@router.post("/resources/{resource_id}/deactivate", **SETTINGS)
async def deactivate_scheduling_resource(
    resource_id: UUID, client: Client
) -> SchedulingResourceModel:
    return SchedulingResourceModel.of(
        await client.scheduling.set_resource_active(client.tenant_id, resource_id, False)
    )


@router.post("/resources/{resource_id}/reactivate", **SETTINGS)
async def reactivate_scheduling_resource(
    resource_id: UUID, client: Client
) -> SchedulingResourceModel:
    return SchedulingResourceModel.of(
        await client.scheduling.set_resource_active(client.tenant_id, resource_id, True)
    )


# ---- hours -------------------------------------------------------------------------------


class SchedulingIntervalModel(BaseModel):
    weekday: int = Field(ge=0, le=6)
    """0 is Monday."""
    starts: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    ends: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")

    @classmethod
    def of(cls, interval: Interval) -> SchedulingIntervalModel:
        return cls(
            weekday=interval.weekday,
            starts=interval.starts.strftime("%H:%M"),
            ends=interval.ends.strftime("%H:%M"),
        )

    def interval(self) -> Interval:
        return Interval(self.weekday, clock(self.starts), clock(self.ends))


class SchedulingWeekResponse(BaseModel):
    intervals: list[SchedulingIntervalModel]


class SchedulingWeekBody(BaseModel):
    intervals: list[SchedulingIntervalModel] = Field(max_length=42)


def _week(intervals: list[Interval]) -> SchedulingWeekResponse:
    return SchedulingWeekResponse(intervals=[SchedulingIntervalModel.of(i) for i in intervals])


@router.get("/resources/{resource_id}/hours", **SEE)
async def get_scheduling_resource_hours(
    resource_id: UUID, client: Client
) -> SchedulingWeekResponse:
    """The resource's own week. Empty: it works its branch's hours."""
    return _week(await client.scheduling.week(client.tenant_id, "resource", resource_id))


@router.put("/resources/{resource_id}/hours", **SETTINGS)
async def set_scheduling_resource_hours(
    resource_id: UUID, body: SchedulingWeekBody, client: Client
) -> SchedulingWeekResponse:
    week = await client.scheduling.set_week(
        client.tenant_id, "resource", resource_id, [i.interval() for i in body.intervals]
    )
    return _week(week)


@router.get("/branches/{branch_id}/hours", **SEE)
async def get_scheduling_branch_hours(branch_id: UUID, client: Client) -> SchedulingWeekResponse:
    return _week(await client.scheduling.week(client.tenant_id, "branch", branch_id))


@router.put("/branches/{branch_id}/hours", **SETTINGS)
async def set_scheduling_branch_hours(
    branch_id: UUID, body: SchedulingWeekBody, client: Client
) -> SchedulingWeekResponse:
    week = await client.scheduling.set_week(
        client.tenant_id, "branch", branch_id, [i.interval() for i in body.intervals]
    )
    return _week(week)


# ---- blocks ------------------------------------------------------------------------------


class SchedulingBlockModel(BaseModel):
    id: UUID
    kind: str
    branch_id: UUID | None
    resource_id: UUID | None
    starts_at: datetime
    ends_at: datetime
    reason: str
    active: bool
    created_by: UUID | None
    created_at: datetime
    removed_at: datetime | None
    removed_by: UUID | None
    yearly: bool
    """A holiday that comes back every year on the same date."""
    series_id: UUID | None

    @classmethod
    def of(cls, block: Block) -> SchedulingBlockModel:
        return cls(
            id=block.id,
            kind=block.kind,
            branch_id=block.branch_id,
            resource_id=block.resource_id,
            starts_at=block.starts_at,
            ends_at=block.ends_at,
            reason=block.reason,
            active=block.active,
            created_by=block.created_by,
            created_at=block.created_at,
            removed_at=block.removed_at,
            removed_by=block.removed_by,
            yearly=block.yearly,
            series_id=block.series_id,
        )


class SchedulingBlocksResponse(BaseModel):
    blocks: list[SchedulingBlockModel]


class SchedulingBlockBody(BaseModel):
    kind: BlockKind
    starts_at: datetime
    ends_at: datetime
    reason: str = Field(default="", max_length=500)
    branch_id: UUID | None = None
    """A holiday: its branch, or none for the whole organization."""
    resource_id: UUID | None = None
    """Time off: its resource."""
    yearly: bool = False
    """A holiday on the same date every year."""


class SchedulingBlockAddedResponse(BaseModel):
    block: SchedulingBlockModel
    booked: list[UUID]
    """Appointments still to happen that it falls on, for a person to move. They stay
    booked."""


@router.get("/blocks", **SEE)
async def list_scheduling_blocks(
    client: Client, starts: datetime, ends: datetime
) -> SchedulingBlocksResponse:
    found = await client.scheduling.blocks(client.tenant_id, starts, ends)
    return SchedulingBlocksResponse(blocks=[SchedulingBlockModel.of(b) for b in found])


@router.post("/blocks", **SETTINGS)
async def add_scheduling_block(
    body: SchedulingBlockBody, client: Client
) -> SchedulingBlockAddedResponse:
    block = await client.scheduling.add_block(
        client.tenant_id,
        client.user_id,
        kind=body.kind,
        starts_at=body.starts_at,
        ends_at=body.ends_at,
        reason=body.reason,
        branch_id=body.branch_id,
        resource_id=body.resource_id,
        yearly=body.yearly,
    )
    booked = await client.scheduling.booked_in(client.tenant_id, block)
    return SchedulingBlockAddedResponse(
        block=SchedulingBlockModel.of(block), booked=[a.id for a in booked]
    )


class SchedulingBlockChangeBody(BaseModel):
    starts_at: datetime
    ends_at: datetime
    reason: str = Field(default="", max_length=500)


@router.put("/blocks/{block_id}", **SETTINGS)
async def change_scheduling_block(
    block_id: UUID, body: SchedulingBlockChangeBody, client: Client
) -> SchedulingBlockAddedResponse:
    """Time off at other times or with another note. The old block is kept, marked
    removed; the answer is the block that takes its place and the appointments still to
    happen that it falls on."""
    block = await client.scheduling.change_block(
        client.tenant_id,
        client.user_id,
        block_id,
        starts_at=body.starts_at,
        ends_at=body.ends_at,
        reason=body.reason,
    )
    booked = await client.scheduling.booked_in(client.tenant_id, block)
    return SchedulingBlockAddedResponse(
        block=SchedulingBlockModel.of(block), booked=[a.id for a in booked]
    )


@router.post("/blocks/{block_id}/remove", **SETTINGS)
async def remove_scheduling_block(
    block_id: UUID, client: Client, every_year: bool = False
) -> SchedulingBlockModel:
    """Kept, marked removed: it no longer blocks. A yearly holiday with `every_year`
    stops repeating: this year's and later years' are removed, earlier ones kept."""
    return SchedulingBlockModel.of(
        await client.scheduling.remove_block(
            client.tenant_id, client.user_id, block_id, every_year=every_year
        )
    )


# ---- types -------------------------------------------------------------------------------


class SchedulingTypeModel(BaseModel):
    id: UUID
    code: str
    name: str
    minutes: int
    buffer_minutes: int
    resource_kinds: list[str]
    mode: str
    active: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, kind: AppointmentType) -> SchedulingTypeModel:
        return cls(
            id=kind.id,
            code=kind.code,
            name=kind.name,
            minutes=kind.minutes,
            buffer_minutes=kind.buffer_minutes,
            resource_kinds=list(kind.resource_kinds),
            mode=kind.mode,
            active=kind.active,
            created_at=kind.created_at,
            updated_at=kind.updated_at,
        )


class SchedulingTypesResponse(BaseModel):
    types: list[SchedulingTypeModel]


class SchedulingTypeBody(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=120)
    minutes: int = Field(ge=5, le=1440)
    buffer_minutes: int = Field(default=0, ge=0, le=480)
    resource_kinds: list[ResourceKind] = Field(min_length=1, max_length=4)
    mode: Mode


class SchedulingTypeChangeBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    minutes: int = Field(ge=5, le=1440)
    buffer_minutes: int = Field(default=0, ge=0, le=480)
    resource_kinds: list[ResourceKind] = Field(min_length=1, max_length=4)
    mode: Mode
    active: bool = True


@router.get("/types", **SEE)
async def list_scheduling_types(
    client: Client, include_inactive: bool = False
) -> SchedulingTypesResponse:
    found = await client.scheduling.types(client.tenant_id, active_only=not include_inactive)
    return SchedulingTypesResponse(types=[SchedulingTypeModel.of(t) for t in found])


@router.post("/types", **SETTINGS)
async def add_scheduling_type(body: SchedulingTypeBody, client: Client) -> SchedulingTypeModel:
    kind = await client.scheduling.add_type(
        client.tenant_id,
        code=body.code,
        name=body.name,
        minutes=body.minutes,
        mode=body.mode,
        buffer_minutes=body.buffer_minutes,
        resource_kinds=body.resource_kinds,
    )
    return SchedulingTypeModel.of(kind)


@router.put("/types/{type_id}", **SETTINGS)
async def change_scheduling_type(
    type_id: UUID, body: SchedulingTypeChangeBody, client: Client
) -> SchedulingTypeModel:
    kind = await client.scheduling.change_type(
        client.tenant_id,
        type_id,
        name=body.name,
        minutes=body.minutes,
        mode=body.mode,
        buffer_minutes=body.buffer_minutes,
        resource_kinds=body.resource_kinds,
        active=body.active,
    )
    return SchedulingTypeModel.of(kind)


# ---- free slots --------------------------------------------------------------------------


class SchedulingSlotModel(BaseModel):
    resource_id: UUID
    starts_at: datetime
    ends_at: datetime
    seats_left: int


class SchedulingSlotsResponse(BaseModel):
    slots: list[SchedulingSlotModel]
    """Soonest first."""
    total: int


@router.get("/slots", **SEE)
async def list_scheduling_slots(
    client: Client,
    type_id: UUID,
    first_day: date,
    last_day: date,
    branch_id: UUID | None = None,
    resource_id: UUID | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> SchedulingSlotsResponse:
    """The free slots of a type, by branch or resource, at most 31 days at a time."""
    found, total = await client.scheduling.slots(
        client.tenant_id,
        type_id=type_id,
        first_day=first_day,
        last_day=last_day,
        branch_id=branch_id,
        resource_id=resource_id,
        limit=limit,
        offset=offset,
    )
    return SchedulingSlotsResponse(slots=[_slot(s) for s in found], total=total)


def _slot(slot: Slot) -> SchedulingSlotModel:
    return SchedulingSlotModel(
        resource_id=slot.resource_id,
        starts_at=slot.starts_at,
        ends_at=slot.ends_at,
        seats_left=slot.seats_left,
    )


# ---- appointments ------------------------------------------------------------------------


class SchedulingAppointmentModel(BaseModel):
    id: UUID
    record_type: str
    record_id: UUID
    order_id: UUID | None
    contact_id: UUID | None
    type_id: UUID | None
    mode: str
    purpose: str
    branch_id: UUID | None
    resource_id: UUID | None
    starts_at: datetime
    ends_at: datetime
    time_zone: str
    local_starts: str
    """The start in the branch's time zone, `YYYY-MM-DDTHH:MM`."""
    local_ends: str
    status: str
    address: str
    reminder: bool
    booked_origin: str
    booked_by: UUID | None
    booked_by_module: str
    decided_at: datetime | None
    decided_by: UUID | None
    rescheduled_from: UUID | None
    rescheduled_to: UUID | None
    reminder_sent_at: datetime | None
    created_at: datetime
    updated_at: datetime
    source: str

    @classmethod
    def of(cls, appointment: Appointment) -> SchedulingAppointmentModel:
        where = zone(appointment.time_zone)
        return cls(
            id=appointment.id,
            record_type=appointment.record_type,
            record_id=appointment.record_id,
            order_id=appointment.order_id,
            contact_id=appointment.contact_id,
            type_id=appointment.type_id,
            mode=appointment.mode,
            purpose=appointment.purpose,
            branch_id=appointment.branch_id,
            resource_id=appointment.resource_id,
            starts_at=appointment.starts_at,
            ends_at=appointment.ends_at,
            time_zone=appointment.time_zone,
            local_starts=appointment.starts_at.astimezone(where).strftime("%Y-%m-%dT%H:%M"),
            local_ends=appointment.ends_at.astimezone(where).strftime("%Y-%m-%dT%H:%M"),
            status=appointment.status,
            address=appointment.address,
            reminder=appointment.reminder,
            booked_origin=appointment.booked_origin,
            booked_by=appointment.booked_by,
            booked_by_module=appointment.booked_by_module,
            decided_at=appointment.decided_at,
            decided_by=appointment.decided_by,
            rescheduled_from=appointment.rescheduled_from,
            rescheduled_to=appointment.rescheduled_to,
            reminder_sent_at=appointment.reminder_sent_at,
            created_at=appointment.created_at,
            updated_at=appointment.updated_at,
            source=appointment.source,
        )


class SchedulingAppointmentsResponse(BaseModel):
    appointments: list[SchedulingAppointmentModel]
    """Soonest first."""
    total: int


class SchedulingBookBody(BaseModel):
    record_type: str = Field(min_length=2, max_length=40)
    record_id: UUID
    type_id: UUID
    starts_at: datetime
    """Without a zone: in the branch's time zone."""
    resource_id: UUID | None = None
    """None: a request a person books later with a resource."""
    branch_id: UUID | None = None
    order_id: UUID | None = None
    contact_id: UUID | None = None
    address: str = Field(default="", max_length=300)
    purpose: str = Field(default="", max_length=60)
    reminder: bool = False
    confirmed: bool = False
    """The contact already agreed the time."""


class SchedulingMoveBody(BaseModel):
    to: Literal["confirmed", "en_route", "done", "cancelled", "no_show"]
    reason: str = Field(default="", max_length=500)


class SchedulingAssignBody(BaseModel):
    resource_id: UUID


class SchedulingRescheduleBody(BaseModel):
    starts_at: datetime
    reason: str = Field(min_length=1, max_length=500)
    resource_id: UUID | None = None
    """None keeps the resource."""


class SchedulingMoveModel(BaseModel):
    at: datetime
    from_status: str | None
    to_status: str
    origin: str
    by_user: UUID | None
    by_module: str
    reason: str

    @classmethod
    def of(cls, move: Move) -> SchedulingMoveModel:
        return cls(
            at=move.at,
            from_status=move.from_status,
            to_status=move.to_status,
            origin=move.origin,
            by_user=move.by_user,
            by_module=move.by_module,
            reason=move.reason,
        )


class SchedulingHistoryResponse(BaseModel):
    moves: list[SchedulingMoveModel]
    """Oldest first."""


@router.get("/appointments", **SEE)
async def list_scheduling_appointments(
    client: Client,
    starts: datetime | None = None,
    ends: datetime | None = None,
    status: Status | None = None,
    resource_id: UUID | None = None,
    branch_id: UUID | None = None,
    record_type: Annotated[str | None, Query(min_length=2, max_length=40)] = None,
    record_id: UUID | None = None,
    order_id: UUID | None = None,
    contact_id: UUID | None = None,
    mode: Mode | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> SchedulingAppointmentsResponse:
    found, total = await client.scheduling.page(
        client.tenant_id,
        starts=starts,
        ends=ends,
        status=status,
        resource_id=resource_id,
        branch_id=branch_id,
        record_type=record_type,
        record_id=record_id,
        order_id=order_id,
        contact_id=contact_id,
        mode=mode,
        limit=limit,
        offset=offset,
    )
    return SchedulingAppointmentsResponse(
        appointments=[SchedulingAppointmentModel.of(a) for a in found], total=total
    )


@router.post("/appointments", **CHANGE)
async def book_scheduling_appointment(
    body: SchedulingBookBody, client: Client
) -> SchedulingAppointmentModel:
    appointment = await client.scheduling.book(
        client.tenant_id,
        BookingDraft(
            record_type=body.record_type,
            record_id=body.record_id,
            type_id=body.type_id,
            starts_at=body.starts_at,
            resource_id=body.resource_id,
            branch_id=body.branch_id,
            order_id=body.order_id,
            contact_id=body.contact_id,
            address=body.address,
            purpose=body.purpose,
            reminder=body.reminder,
            status="confirmed" if body.confirmed else None,
        ),
        _person(client),
    )
    return SchedulingAppointmentModel.of(appointment)


@router.get("/appointments/{appointment_id}", **SEE)
async def get_scheduling_appointment(
    appointment_id: UUID, client: Client
) -> SchedulingAppointmentModel:
    return SchedulingAppointmentModel.of(
        await client.scheduling.appointment(client.tenant_id, appointment_id)
    )


@router.get("/appointments/{appointment_id}/history", **SEE)
async def get_scheduling_appointment_history(
    appointment_id: UUID, client: Client
) -> SchedulingHistoryResponse:
    moves = await client.scheduling.history(client.tenant_id, appointment_id)
    return SchedulingHistoryResponse(moves=[SchedulingMoveModel.of(m) for m in moves])


@router.post("/appointments/{appointment_id}/status", **CHANGE)
async def move_scheduling_appointment(
    appointment_id: UUID, body: SchedulingMoveBody, client: Client
) -> SchedulingAppointmentModel:
    """Confirm, on the way, done, cancel (a reason), no-show (a reason)."""
    moved = await client.scheduling.move(
        client.tenant_id, appointment_id, body.to, _person(client), body.reason
    )
    return SchedulingAppointmentModel.of(moved)


@router.post("/appointments/{appointment_id}/assign", **CHANGE)
async def assign_scheduling_appointment(
    appointment_id: UUID, body: SchedulingAssignBody, client: Client
) -> SchedulingAppointmentModel:
    """Book a request with a resource."""
    booked = await client.scheduling.assign(
        client.tenant_id, appointment_id, body.resource_id, _person(client)
    )
    return SchedulingAppointmentModel.of(booked)


@router.post("/appointments/{appointment_id}/reschedule", **CHANGE)
async def reschedule_scheduling_appointment(
    appointment_id: UUID, body: SchedulingRescheduleBody, client: Client
) -> SchedulingAppointmentModel:
    """The new appointment; the old one is kept as rescheduled and points at it."""
    new = await client.scheduling.reschedule(
        client.tenant_id,
        appointment_id,
        _person(client),
        starts_at=body.starts_at,
        reason=body.reason,
        resource_id=body.resource_id,
    )
    return SchedulingAppointmentModel.of(new)


# ---- settings ----------------------------------------------------------------------------


class SchedulingSettingsModel(BaseModel):
    reminder_hours: int = Field(ge=0, le=168)
    confirm_alert_hours: int = Field(ge=0, le=336)
    send_confirmations: bool
    order_moves: dict[str, str] = Field(default_factory=dict, max_length=len(ORDER_EVENTS))
    """The order status an order moves to on each appointment event (`booked`,
    `confirmed`, `en_route`, `done`, `no_show`). Empty: booking moves no order."""


def _settings(found: Settings) -> SchedulingSettingsModel:
    return SchedulingSettingsModel(
        reminder_hours=found.reminder_hours,
        confirm_alert_hours=found.confirm_alert_hours,
        send_confirmations=found.send_confirmations,
        order_moves=dict(found.order_moves),
    )


@router.get("/settings", **SEE)
async def get_scheduling_settings(client: Client) -> SchedulingSettingsModel:
    return _settings(await client.scheduling.settings(client.tenant_id))


@router.put("/settings", **SETTINGS)
async def save_scheduling_settings(
    body: SchedulingSettingsModel, client: Client
) -> SchedulingSettingsModel:
    saved = await client.scheduling.save_settings(
        Settings(
            tenant_id=client.tenant_id,
            reminder_hours=body.reminder_hours,
            confirm_alert_hours=body.confirm_alert_hours,
            send_confirmations=body.send_confirmations,
            order_moves={k: v for k, v in body.order_moves.items() if v},
        ),
        client.user_id,
    )
    return _settings(saved)


# ---- repeating hours and one-day changes -------------------------------------------------


class SchedulingHourRuleModel(BaseModel):
    id: UUID
    owner: str
    owner_id: UUID
    starts_on: date
    ends_on: date | None
    every_weeks: int
    intervals: list[SchedulingIntervalModel]
    note: str
    split_from: UUID | None
    active: bool
    created_at: datetime
    created_by: UUID | None

    @classmethod
    def of(cls, rule: HoursRule) -> SchedulingHourRuleModel:
        return cls(
            id=rule.id,
            owner=rule.owner,
            owner_id=rule.owner_id,
            starts_on=rule.starts_on,
            ends_on=rule.ends_on,
            every_weeks=rule.every_weeks,
            intervals=[SchedulingIntervalModel.of(i) for i in rule.intervals],
            note=rule.note,
            split_from=rule.split_from,
            active=rule.active,
            created_at=rule.created_at,
            created_by=rule.created_by,
        )


class SchedulingHourRulesResponse(BaseModel):
    rules: list[SchedulingHourRuleModel]
    """By first day."""


class SchedulingHourRuleBody(BaseModel):
    starts_on: date
    ends_on: date | None = None
    every_weeks: int = Field(default=1, ge=1, le=4)
    intervals: list[SchedulingIntervalModel] = Field(max_length=42)
    note: str = Field(default="", max_length=500)


class SchedulingHourRuleEndBody(BaseModel):
    last_day: date


class SchedulingHourSplitBody(BaseModel):
    from_day: date
    """The first day of the new hours; the series ends the day before."""
    intervals: list[SchedulingIntervalModel] = Field(max_length=42)
    every_weeks: int | None = Field(default=None, ge=1, le=4)
    """None keeps the series' repeat."""
    note: str = Field(default="", max_length=500)


class SchedulingClashesResponse(BaseModel):
    clashes: list[SchedulingAppointmentModel]
    """Appointments still to happen (the next 90 days) that fall outside the hours. They
    stay booked, for a person to give to another resource or move."""


class SchedulingHourRuleSavedResponse(BaseModel):
    rule: SchedulingHourRuleModel
    clashes: list[SchedulingAppointmentModel]


class SchedulingHourSplitResponse(BaseModel):
    ended: SchedulingHourRuleModel
    rule: SchedulingHourRuleModel
    clashes: list[SchedulingAppointmentModel]


OwnerPath = Literal["resources", "branches"]


def _owner_path(owner: OwnerPath) -> HoursOwner:
    return "branch" if owner == "branches" else "resource"


def _clashes(found: list[Appointment]) -> list[SchedulingAppointmentModel]:
    return [SchedulingAppointmentModel.of(a) for a in found]


@router.get("/{owner}/{owner_id}/hour-rules", **SEE)
async def list_scheduling_hour_rules(
    owner: OwnerPath, owner_id: UUID, client: Client
) -> SchedulingHourRulesResponse:
    """A resource's or a branch's repeating series of hours, ended ones too."""
    found = await client.scheduling.hour_rules(client.tenant_id, _owner_path(owner), owner_id)
    return SchedulingHourRulesResponse(rules=[SchedulingHourRuleModel.of(r) for r in found])


@router.post("/{owner}/{owner_id}/hour-rules", **SETTINGS)
async def add_scheduling_hour_rule(
    owner: OwnerPath, owner_id: UUID, body: SchedulingHourRuleBody, client: Client
) -> SchedulingHourRuleSavedResponse:
    rule, clashes = await client.scheduling.add_hour_rule(
        client.tenant_id,
        client.user_id,
        _owner_path(owner),
        owner_id,
        starts_on=body.starts_on,
        ends_on=body.ends_on,
        every_weeks=body.every_weeks,
        intervals=[i.interval() for i in body.intervals],
        note=body.note,
    )
    return SchedulingHourRuleSavedResponse(
        rule=SchedulingHourRuleModel.of(rule), clashes=_clashes(clashes)
    )


@router.post("/hour-rules/{rule_id}/end", **SETTINGS)
async def end_scheduling_hour_rule(
    rule_id: UUID, body: SchedulingHourRuleEndBody, client: Client
) -> SchedulingHourRuleSavedResponse:
    """The series stops after the last day. Kept; ended before it started, switched off."""
    rule, clashes = await client.scheduling.end_hour_rule(
        client.tenant_id, client.user_id, rule_id, body.last_day
    )
    return SchedulingHourRuleSavedResponse(
        rule=SchedulingHourRuleModel.of(rule), clashes=_clashes(clashes)
    )


@router.post("/hour-rules/{rule_id}/split/preview", **SEE)
async def preview_scheduling_hour_split(
    rule_id: UUID, body: SchedulingHourSplitBody, client: Client
) -> SchedulingClashesResponse:
    """What splitting the series would leave outside the hours. Nothing is saved."""
    found = await client.scheduling.preview_split(
        client.tenant_id,
        rule_id,
        from_day=body.from_day,
        intervals=[i.interval() for i in body.intervals],
        every_weeks=body.every_weeks,
    )
    return SchedulingClashesResponse(clashes=_clashes(found))


@router.post("/hour-rules/{rule_id}/split", **SETTINGS)
async def split_scheduling_hour_rule(
    rule_id: UUID, body: SchedulingHourSplitBody, client: Client
) -> SchedulingHourSplitResponse:
    """The series ends the day before `from_day`; a new one with these hours starts then."""
    ended, new, clashes = await client.scheduling.split_rule(
        client.tenant_id,
        client.user_id,
        rule_id,
        from_day=body.from_day,
        intervals=[i.interval() for i in body.intervals],
        every_weeks=body.every_weeks,
        note=body.note,
    )
    return SchedulingHourSplitResponse(
        ended=SchedulingHourRuleModel.of(ended),
        rule=SchedulingHourRuleModel.of(new),
        clashes=_clashes(clashes),
    )


class SchedulingStretchModel(BaseModel):
    starts: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    ends: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class SchedulingHourExceptionModel(BaseModel):
    id: UUID
    owner: str
    owner_id: UUID
    day: date
    stretches: list[SchedulingStretchModel]
    """Empty: not working that day."""
    reason: str
    active: bool
    created_at: datetime
    created_by: UUID | None
    capacity: int | None = None
    """Appointments at one time in these hours; None: the resource's own capacity."""
    type_ids: list[UUID] = []
    """The appointment types these hours are kept for; empty: any type."""

    @classmethod
    def of(cls, change: HoursException) -> SchedulingHourExceptionModel:
        return cls(
            id=change.id,
            owner=change.owner,
            owner_id=change.owner_id,
            day=change.day,
            stretches=[
                SchedulingStretchModel(starts=a.strftime("%H:%M"), ends=b.strftime("%H:%M"))
                for a, b in change.stretches
            ],
            reason=change.reason,
            active=change.active,
            created_at=change.created_at,
            created_by=change.created_by,
            capacity=change.capacity,
            type_ids=list(change.type_ids),
        )


class SchedulingHourExceptionsResponse(BaseModel):
    exceptions: list[SchedulingHourExceptionModel]
    """By day."""


class SchedulingHourExceptionBody(BaseModel):
    day: date
    stretches: list[SchedulingStretchModel] = Field(default_factory=list, max_length=6)
    reason: str = Field(default="", max_length=500)
    capacity: int | None = Field(default=None, ge=1, le=100)
    """Appointments at one time in these hours (the old "Max Booking Per Slot"); None:
    the resource's own capacity."""
    type_ids: list[UUID] = Field(default_factory=list, max_length=20)
    """The appointment types these hours are kept for (the old "Appointment Booking
    Type"); empty: any type."""


class SchedulingHourExceptionSavedResponse(BaseModel):
    exception: SchedulingHourExceptionModel
    clashes: list[SchedulingAppointmentModel]


@router.get("/{owner}/{owner_id}/hour-exceptions", **SEE)
async def list_scheduling_hour_exceptions(
    owner: OwnerPath, owner_id: UUID, client: Client, first_day: date, last_day: date
) -> SchedulingHourExceptionsResponse:
    found = await client.scheduling.hour_exceptions(
        client.tenant_id, _owner_path(owner), owner_id, first_day, last_day
    )
    return SchedulingHourExceptionsResponse(
        exceptions=[SchedulingHourExceptionModel.of(e) for e in found]
    )


@router.post("/{owner}/{owner_id}/hour-exceptions", **SETTINGS)
async def add_scheduling_hour_exception(
    owner: OwnerPath, owner_id: UUID, body: SchedulingHourExceptionBody, client: Client
) -> SchedulingHourExceptionSavedResponse:
    """Other hours, or none, for one day. It replaces an earlier change of that day."""
    change, clashes = await client.scheduling.add_hour_exception(
        client.tenant_id,
        client.user_id,
        _owner_path(owner),
        owner_id,
        day=body.day,
        stretches=[(clock(s.starts), clock(s.ends)) for s in body.stretches],
        reason=body.reason,
        capacity=body.capacity,
        type_ids=body.type_ids,
    )
    return SchedulingHourExceptionSavedResponse(
        exception=SchedulingHourExceptionModel.of(change), clashes=_clashes(clashes)
    )


@router.post("/hour-exceptions/{exception_id}/remove", **SETTINGS)
async def remove_scheduling_hour_exception(
    exception_id: UUID, client: Client
) -> SchedulingHourExceptionModel:
    """Kept, marked removed: the day goes back to its series or week."""
    return SchedulingHourExceptionModel.of(
        await client.scheduling.remove_hour_exception(client.tenant_id, exception_id)
    )


@router.get("/{owner}/{owner_id}/clashes", **SEE)
async def list_scheduling_clashes(
    owner: OwnerPath, owner_id: UUID, client: Client, first_day: date
) -> SchedulingClashesResponse:
    """Appointments still to happen in the next 90 days outside the owner's hours."""
    found = await client.scheduling.clashes(
        client.tenant_id, _owner_path(owner), owner_id, first_day
    )
    return SchedulingClashesResponse(clashes=_clashes(found))


# ---- another resource, capacity and the calendar ---------------------------------------


class SchedulingReassignBody(BaseModel):
    resource_id: UUID
    reason: str = Field(default="", max_length=500)


@router.post("/appointments/{appointment_id}/reassign", **CHANGE)
async def reassign_scheduling_appointment(
    appointment_id: UUID, body: SchedulingReassignBody, client: Client
) -> SchedulingAppointmentModel:
    """Give a booked or confirmed appointment to another resource at the same time."""
    moved = await client.scheduling.reassign(
        client.tenant_id, appointment_id, body.resource_id, _person(client), body.reason
    )
    return SchedulingAppointmentModel.of(moved)


class SchedulingLoadModel(BaseModel):
    resource_id: UUID
    name: str
    kind: str
    branch_id: UUID | None
    working_minutes: int
    held_minutes: int
    free_minutes: int
    used_percent: int
    appointments: int
    capacity: int

    @classmethod
    def of(cls, resource: Resource, load: Load) -> SchedulingLoadModel:
        return cls(
            resource_id=resource.id,
            name=resource.name,
            kind=resource.kind,
            branch_id=resource.branch_id,
            working_minutes=load.working_minutes,
            held_minutes=load.held_minutes,
            free_minutes=load.free_minutes,
            used_percent=load.used_percent,
            appointments=load.appointments,
            capacity=load.capacity,
        )


class SchedulingCapacityResponse(BaseModel):
    day: date
    resources: list[SchedulingLoadModel]
    """By name."""


@router.get("/capacity", **SEE)
async def get_scheduling_capacity(
    client: Client, day: date, branch_id: UUID | None = None
) -> SchedulingCapacityResponse:
    """Each active resource's day: working minutes (less holidays and time off), minutes
    held, what is free."""
    found = await client.scheduling.capacity(client.tenant_id, day, branch_id=branch_id)
    ordered = sorted(found, key=lambda pair: pair[0].name)
    return SchedulingCapacityResponse(
        day=day, resources=[SchedulingLoadModel.of(r, load) for r, load in ordered]
    )


class SchedulingDayCountModel(BaseModel):
    day: date
    status: str
    count: int


class SchedulingCalendarResponse(BaseModel):
    time_zone: str
    days: list[SchedulingDayCountModel]
    """How many appointments start each day, by status."""


@router.get("/calendar", **SEE)
async def get_scheduling_calendar(
    client: Client,
    first_day: date,
    last_day: date,
    resource_id: UUID | None = None,
    branch_id: UUID | None = None,
) -> SchedulingCalendarResponse:
    """A week or a month at a glance, at most 62 days."""
    time_zone, counts = await client.scheduling.calendar(
        client.tenant_id,
        first_day=first_day,
        last_day=last_day,
        resource_id=resource_id,
        branch_id=branch_id,
    )
    return SchedulingCalendarResponse(
        time_zone=time_zone,
        days=[SchedulingDayCountModel(day=d, status=s, count=n) for d, s, n in counts],
    )


# ---- holiday rules (t_0086) ------------------------------------------------------------

ObservedName = Literal["actual", "nearest_weekday", "next_monday", "previous_friday"]


class SchedulingHolidayRuleModel(BaseModel):
    id: UUID
    title: str
    kind: Literal["fixed", "floating"]
    month: int
    day: int | None
    weekday: int | None
    """0 for Monday to 6 for Sunday."""
    occurrence: int | None
    """1 to 4, or 5 for the last."""
    observed: ObservedName
    description: str
    branch_id: UUID | None
    """None: every branch occurrences are generated for."""
    active: bool
    created_at: datetime
    created_by: UUID | None
    next_dates: list[date]
    """The observed day this year and the next four."""

    @classmethod
    def of(cls, rule: HolidayRule, *, today: date) -> SchedulingHolidayRuleModel:
        dates = [observed_on(rule, today.year + n) for n in range(5)]
        return cls(
            id=rule.id,
            title=rule.title,
            kind=rule.kind,
            month=rule.month,
            day=rule.day,
            weekday=rule.weekday,
            occurrence=rule.occurrence,
            observed=rule.observed,
            description=rule.description,
            branch_id=rule.branch_id,
            active=rule.active,
            created_at=rule.created_at,
            created_by=rule.created_by,
            next_dates=[d for d in dates if d is not None],
        )


class SchedulingHolidayRulesResponse(BaseModel):
    rules: list[SchedulingHolidayRuleModel]
    observed_rules: dict[str, str]
    """Each observed rule's code and what it means."""


class SchedulingHolidayRuleBody(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    kind: Literal["fixed", "floating"]
    month: int = Field(ge=1, le=12)
    day: int | None = Field(default=None, ge=1, le=31)
    weekday: int | None = Field(default=None, ge=0, le=6)
    occurrence: int | None = Field(default=None, ge=1, le=5)
    observed: ObservedName = "actual"
    description: str = Field(default="", max_length=1000)
    branch_id: UUID | None = None


class SchedulingHolidayGenerateBody(BaseModel):
    first_year: int
    last_year: int
    branch_ids: list[UUID] = Field(default_factory=list, max_length=100)
    """The branches a rule without its own branch closes."""
    rule_id: UUID | None = None
    """Only this rule. None: every active rule."""


class SchedulingHolidayOccurrenceModel(BaseModel):
    rule_id: UUID
    branch_id: UUID
    day: date
    added: bool
    """False: the branch already had a change of hours that day, which was kept."""


class SchedulingHolidayGenerateResponse(BaseModel):
    occurrences: list[SchedulingHolidayOccurrenceModel]
    added: int


@router.get("/holiday-rules", **SEE)
async def list_scheduling_holiday_rules(client: Client) -> SchedulingHolidayRulesResponse:
    """The organization's repeating holidays, active ones first."""
    today = date.today()
    return SchedulingHolidayRulesResponse(
        rules=[
            SchedulingHolidayRuleModel.of(rule, today=today)
            for rule in await client.need_holidays().rules(client.tenant_id)
        ],
        observed_rules=dict(OBSERVED_LABELS),
    )


@router.post("/holiday-rules", **SETTINGS)
async def add_scheduling_holiday_rule(
    body: SchedulingHolidayRuleBody, client: Client
) -> SchedulingHolidayRuleModel:
    """A fixed holiday (month and day) or a floating one (the nth weekday of a month), and
    the day it is observed when it falls on a weekend. Generate its occurrences to close the
    branches on those days."""
    rule = await client.need_holidays().add(
        client.tenant_id,
        client.user_id,
        HolidayInput(
            title=body.title,
            kind=body.kind,
            month=body.month,
            day=body.day,
            weekday=body.weekday,
            occurrence=body.occurrence,
            observed=body.observed,
            description=body.description,
            branch_id=body.branch_id,
        ),
    )
    return SchedulingHolidayRuleModel.of(rule, today=date.today())


@router.post("/holiday-rules/generate", **SETTINGS)
async def generate_scheduling_holidays(
    body: SchedulingHolidayGenerateBody, client: Client
) -> SchedulingHolidayGenerateResponse:
    """Close the branches on each rule's observed day of each year (at most ten years). A
    day a branch already has a change of hours for is kept, so running it again adds
    nothing twice."""
    made = await client.need_holidays().generate(
        client.tenant_id,
        client.user_id,
        first_year=body.first_year,
        last_year=body.last_year,
        branch_ids=body.branch_ids,
        rule_id=body.rule_id,
    )
    return SchedulingHolidayGenerateResponse(
        occurrences=[
            SchedulingHolidayOccurrenceModel(
                rule_id=item.rule_id, branch_id=item.branch_id, day=item.day, added=item.added
            )
            for item in made
        ],
        added=sum(1 for item in made if item.added),
    )


@router.post("/holiday-rules/{rule_id}/remove", **SETTINGS)
async def remove_scheduling_holiday_rule(
    rule_id: UUID, client: Client
) -> SchedulingHolidayRuleModel:
    """Kept, marked removed: it makes no more occurrences; the closed days made stay."""
    rule = await client.need_holidays().remove(client.tenant_id, rule_id)
    return SchedulingHolidayRuleModel.of(rule, today=date.today())
