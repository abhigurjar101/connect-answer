"""What the scheduling use cases need from storage and from the modules around them.

A branch and its time zone are kept by `tenants`, a message leaves through `messaging`, and
a "Needs you" item is kept by `workqueue`; the host wires each port, so scheduling imports
no other module.
"""

from __future__ import annotations

import builtins
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, Protocol
from uuid import UUID

from connect.modules.scheduling.domain.appointments import Appointment, Move, Status
from connect.modules.scheduling.domain.calendar import (
    AppointmentType,
    Block,
    HoursException,
    HoursOwner,
    HoursRule,
    Interval,
    Mode,
    Resource,
    ResourceKind,
    Settings,
)
from connect.modules.scheduling.domain.routes import (
    Position,
    PushDevice,
    Route,
    RouteNotice,
    RouteStatus,
    Stop,
)

Held = tuple[datetime, datetime, int]
"""A hold on a resource: from, until, and its seat."""


class SchedulingStore(Protocol):
    # ---- resources
    async def add_resource(self, resource: Resource) -> None: ...

    async def get_resource(self, tenant_id: UUID, resource_id: UUID) -> Resource | None: ...

    async def save_resource(self, resource: Resource) -> None: ...

    async def resources(
        self,
        tenant_id: UUID,
        *,
        branch_id: UUID | None,
        kind: ResourceKind | None,
        active_only: bool,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Resource], int]:
        """By name, and how many fit in all."""
        ...

    async def lock_resource(self, tenant_id: UUID, resource_id: UUID) -> None:
        """Hold the resource's bookings until the transaction ends, so two bookings at once
        count each other's seats."""
        ...

    # ---- hours
    async def week(
        self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID
    ) -> builtins.list[Interval]: ...

    async def replace_week(
        self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID, week: Sequence[Interval]
    ) -> None: ...

    async def rules(
        self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID
    ) -> builtins.list[HoursRule]:
        """Every series of the owner, ended ones too, by first day."""
        ...

    async def get_rule(self, tenant_id: UUID, rule_id: UUID) -> HoursRule | None: ...

    async def add_rule(self, rule: HoursRule) -> None: ...

    async def save_rule(self, rule: HoursRule) -> None:
        """Only its last day and whether it is active change."""
        ...

    async def exceptions(
        self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID, first: date, last: date
    ) -> builtins.list[HoursException]:
        """The owner's one-day changes from `first` to `last`, removed ones too, oldest
        made first."""
        ...

    async def get_exception(self, tenant_id: UUID, exception_id: UUID) -> HoursException | None: ...

    async def add_exception(self, exception: HoursException) -> None: ...

    async def save_exception(self, exception: HoursException) -> None: ...

    # ---- blocks
    async def add_block(self, block: Block) -> None: ...

    async def get_block(self, tenant_id: UUID, block_id: UUID) -> Block | None: ...

    async def save_block(self, block: Block) -> None: ...

    async def blocks(
        self, tenant_id: UUID, starts: datetime, ends: datetime, *, active_only: bool
    ) -> builtins.list[Block]:
        """Every block overlapping the range, soonest first."""
        ...

    async def yearly(self, tenant_id: UUID) -> builtins.list[Block]:
        """Every block of a yearly holiday (`series_id` set), removed ones too."""
        ...

    # ---- types
    async def add_type(self, kind: AppointmentType) -> None:
        """A code already used is refused (`ConflictError`)."""
        ...

    async def get_type(self, tenant_id: UUID, type_id: UUID) -> AppointmentType | None: ...

    async def save_type(self, kind: AppointmentType) -> None: ...

    async def types(self, tenant_id: UUID, *, active_only: bool) -> builtins.list[AppointmentType]:
        """By name."""
        ...

    # ---- appointments
    async def add_appointment(self, appointment: Appointment) -> None:
        """The database refuses a hold on a seat already held at an overlapping time; that
        is raised as a `ConflictError`."""
        ...

    async def get_appointment(
        self, tenant_id: UUID, appointment_id: UUID
    ) -> Appointment | None: ...

    async def lock_appointment(
        self, tenant_id: UUID, appointment_id: UUID
    ) -> Appointment | None: ...

    async def save_appointment(self, appointment: Appointment) -> None:
        """As `add_appointment`, the database refuses a seat held twice."""
        ...

    async def appointments(
        self,
        tenant_id: UUID,
        *,
        starts: datetime | None,
        ends: datetime | None,
        statuses: Collection[Status],
        resource_id: UUID | None,
        branch_id: UUID | None,
        record_type: str | None,
        record_id: UUID | None,
        order_id: UUID | None,
        contact_id: UUID | None,
        limit: int,
        offset: int,
        mode: Mode | None = None,
    ) -> tuple[builtins.list[Appointment], int]:
        """Soonest first, and how many fit in all."""
        ...

    async def day_counts(
        self,
        tenant_id: UUID,
        *,
        starts: datetime,
        ends: datetime,
        time_zone: str,
        resource_id: UUID | None,
        branch_id: UUID | None,
    ) -> builtins.list[tuple[date, Status, int]]:
        """How many appointments start on each local day in the time zone, by status."""
        ...

    async def held(
        self, tenant_id: UUID, resource_ids: Sequence[UUID], starts: datetime, ends: datetime
    ) -> dict[UUID, builtins.list[Held]]:
        """The holds on these resources overlapping the range, by resource."""
        ...

    async def starts_between(
        self, tenant_id: UUID, record_type: str, starts: datetime, ends: datetime
    ) -> builtins.list[datetime]:
        """The start of every appointment of this record type still to happen or done,
        starting in the range: one entry per appointment."""
        ...

    async def due_reminders(
        self, tenant_id: UUID, now: datetime, until: datetime
    ) -> builtins.list[Appointment]:
        """Booked or confirmed, sending its own messages, with a contact, no reminder sent
        yet, starting after now and by `until`."""
        ...

    async def unconfirmed(
        self, tenant_id: UUID, now: datetime, until: datetime
    ) -> builtins.list[Appointment]:
        """Requested or booked, not flagged yet, starting after now and by `until`."""
        ...

    async def add_move(self, move: Move) -> None: ...

    async def moves(self, tenant_id: UUID, appointment_id: UUID) -> builtins.list[Move]:
        """Oldest first."""
        ...

    async def repoint_contact(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        """Every appointment of contact `from_id` now names `to_id`."""
        ...

    # ---- settings
    async def settings(self, tenant_id: UUID) -> Settings | None: ...

    async def save_settings(self, settings: Settings) -> None: ...


class Branches(Protocol):
    """The organization's branches, kept by `tenants`."""

    async def time_zone(self, tenant_id: UUID, branch_id: UUID) -> str | None:
        """The branch's time zone ("" when it names none), or None when it is not one of
        the organization's branches."""
        ...

    async def default_zone(self, tenant_id: UUID) -> str:
        """The organization's own time zone, "" when there is none."""
        ...


NoticeKind = Literal["confirmation", "reminder"]


class Notices(Protocol):
    """A confirmation or a reminder to the appointment's contact, sent by `messaging`,
    which asks the contact's consent and keeps the quiet hours."""

    async def send(self, appointment: Appointment, kind: NoticeKind) -> bool:
        """Whether a message was kept for it (sent, held for the quiet hours or blocked);
        never raises for a refusal or a provider's failure."""
        ...


class WorkQueue(Protocol):
    """A "Needs you" item for an appointment not confirmed close to its time, kept by
    `workqueue`."""

    async def raise_unconfirmed(self, appointment: Appointment, summary: str) -> None: ...


class AppointmentWatcher(Protocol):
    """Told of every booking (`before` None) and every move, after it is kept, in the same
    transaction: integrations queues an HL7 message for a partner that asked."""

    async def appointment_moved(self, appointment: Appointment, before: Status | None) -> None: ...


class OrderEvents(Protocol):
    """Moves an appointment's order to the status the client chose for a booking event,
    through orders' own service (and so the order workflow). Never raises: an order that
    cannot move is left as it is and a person is told."""

    async def appointment_event(self, appointment: Appointment, event: str, to: str) -> None: ...


# ---- routes ------------------------------------------------------------------------------


class RouteStore(Protocol):
    async def add_route(self, route: Route) -> None:
        """A second open route for one resource on one day is refused (`ConflictError`)."""
        ...

    async def get_route(self, tenant_id: UUID, route_id: UUID) -> Route | None: ...

    async def lock_route(self, tenant_id: UUID, route_id: UUID) -> Route | None: ...

    async def save_route(self, route: Route) -> None: ...

    async def routes(
        self,
        tenant_id: UUID,
        *,
        day: date | None,
        resource_ids: Sequence[UUID] | None,
        statuses: Collection[RouteStatus],
    ) -> builtins.list[Route]:
        """By day, then by when made."""
        ...

    async def stops(self, tenant_id: UUID, route_id: UUID) -> builtins.list[Stop]:
        """The route's stops, taken off ones too, by position."""
        ...

    async def get_stop(self, tenant_id: UUID, stop_id: UUID) -> Stop | None: ...

    async def add_stop(self, stop: Stop) -> None:
        """An appointment already on a route (a live stop) is refused (`ConflictError`)."""
        ...

    async def save_stop(self, stop: Stop) -> None: ...

    async def live_stops_of(
        self, tenant_id: UUID, appointment_ids: Sequence[UUID]
    ) -> builtins.list[Stop]:
        """The live stops of these appointments, on any route."""
        ...

    async def transfer_stops_of(
        self, tenant_id: UUID, transfer_ids: Sequence[UUID]
    ) -> builtins.list[Stop]:
        """The live stops (pickups and drops) of these transfers, on any route."""
        ...

    async def position(self, tenant_id: UUID, resource_id: UUID) -> Position | None: ...

    async def positions(self, tenant_id: UUID) -> builtins.list[Position]: ...

    async def save_position(self, position: Position) -> None:
        """Replaces the resource's last position."""
        ...

    async def forget_position(self, tenant_id: UUID, resource_id: UUID) -> None: ...

    async def forget_positions_before(self, tenant_id: UUID, before: datetime) -> int: ...


class Depots(Protocol):
    """Where a branch's routes start, from `tenants`."""

    async def start_address(self, tenant_id: UUID, branch_id: UUID | None) -> str:
        """The branch's address on one line ("" when it has none); without a branch, the
        organization's default branch."""
        ...


@dataclass(frozen=True, slots=True)
class StopFacts:
    """What a technician's stop shows beside the appointment, asked of the modules that
    keep the record."""

    title: str = ""
    """Who the stop is for: the contact's name."""
    phone: str = ""
    order_number: str = ""


class StopDetails(Protocol):
    async def facts(self, tenant_id: UUID, appointment: Appointment) -> StopFacts: ...

    async def order_by_number(self, tenant_id: UUID, number: str) -> UUID | None: ...


class Deliveries(Protocol):
    """What a stop's end means to its order, through orders' own delivery service."""

    async def delivered(
        self, tenant_id: UUID, order_id: UUID, *, proof_document_id: UUID | None, by: UUID
    ) -> None:
        """The order is delivered (its stock leaves) with the signed ticket as proof. An
        order already delivered is left as it is."""
        ...

    async def not_delivered(
        self, tenant_id: UUID, appointment: Appointment, reason: str, *, by: UUID
    ) -> None:
        """A "Needs you" item on the order (or the appointment) so a person books again."""
        ...


class ProofFiles(Protocol):
    """A photo taken at a stop, kept by `documents` on the appointment's order (or
    record)."""

    async def keep_photo(
        self,
        tenant_id: UUID,
        appointment: Appointment,
        data: bytes,
        content_type: str,
        *,
        by: UUID,
    ) -> UUID: ...

    async def known(self, tenant_id: UUID, appointment: Appointment, document_id: UUID) -> bool:
        """The document is one of the appointment's order (or record)."""
        ...


@dataclass(frozen=True, slots=True)
class TransferPlace:
    location_id: UUID
    name: str
    address: str
    """On one line; "" when the location has none."""
    branch_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class TransferFacts:
    """An inventory transfer as a route sees it: where from, where to, how much. Kept by
    `inventory`; read through the `Transfers` port."""

    id: UUID
    number: str
    status: str
    """requested, shipped, received or cancelled."""
    source: TransferPlace
    destination: TransferPlace
    units: int
    lines: int
    requested_at: datetime


class Transfers(Protocol):
    """Inventory's two-step transfers, through inventory's own transfer service (wired by
    the host; scheduling never imports inventory)."""

    async def open_transfers(self, tenant_id: UUID) -> builtins.list[TransferFacts]:
        """Transfers requested or shipped, oldest first."""
        ...

    async def transfer(self, tenant_id: UUID, transfer_id: UUID) -> TransferFacts | None: ...

    async def ship(
        self, tenant_id: UUID, transfer_id: UUID, *, by: UUID, carried_by: str
    ) -> TransferFacts:
        """Picked up: the stock leaves the source and is in transit."""
        ...

    async def receive(self, tenant_id: UUID, transfer_id: UUID, *, by: UUID) -> TransferFacts:
        """Dropped off: everything sent arrived at the destination."""
        ...

    async def not_moved(self, tenant_id: UUID, transfer_id: UUID, reason: str, *, by: UUID) -> None:
        """A "Needs you" item on the transfer: it was not picked up or not dropped off."""
        ...


class ServiceAreas(Protocol):
    """Which of the client's stock locations serve a ZIP code, best first (inventory's
    service areas, wired by the host)."""

    async def serving(self, tenant_id: UUID, postal_code: str) -> builtins.list[TransferPlace]: ...


class RouteNotices(Protocol):
    """Tells a technician their route was given to them, changed or cancelled (a push
    notice to their phones). Never raises; never names a person or a place."""

    async def route_changed(
        self, route: Route, user_id: UUID, stops: int, what: RouteNotice
    ) -> None: ...


class PushDevices(Protocol):
    async def register(self, device: PushDevice, *, keep: int) -> PushDevice:
        """Adds the phone or, for a token already known, names it this person's and marks
        it seen; at most `keep` phones a person (the one seen longest ago goes)."""
        ...

    async def devices(self, tenant_id: UUID, user_id: UUID) -> builtins.list[PushDevice]: ...

    async def forget(self, tenant_id: UUID, token: str, *, user_id: UUID | None = None) -> bool:
        """Forgets a token (only this person's, when a person is given)."""
        ...
