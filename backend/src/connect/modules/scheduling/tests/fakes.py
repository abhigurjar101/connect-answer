"""In-memory stand-ins for scheduling's ports. The store refuses a seat held twice at
overlapping times, as the database's exclusion constraint does."""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from uuid import UUID

from connect.modules.scheduling.application.ports import (
    Held,
    NoticeKind,
    StopFacts,
    TransferFacts,
    TransferPlace,
)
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
    zone,
)
from connect.modules.scheduling.domain.routes import (
    Position,
    PushDevice,
    Route,
    RouteNotice,
    RouteStatus,
    Stop,
)
from connect.platform.common.errors import ConflictError


def _clash(a: Appointment, b: Appointment) -> bool:
    return (
        a.id != b.id
        and a.held_until is not None
        and b.held_until is not None
        and a.tenant_id == b.tenant_id
        and a.resource_id == b.resource_id
        and a.seat == b.seat
        and a.starts_at < b.held_until
        and b.starts_at < a.held_until
    )


@dataclass
class MemorySchedulingStore:
    resources_by_id: dict[UUID, Resource] = field(default_factory=dict[UUID, Resource])
    weeks: dict[tuple[UUID, str, UUID], list[Interval]] = field(
        default_factory=dict[tuple[UUID, str, UUID], list[Interval]]
    )
    blocks_by_id: dict[UUID, Block] = field(default_factory=dict[UUID, Block])
    types_by_id: dict[UUID, AppointmentType] = field(default_factory=dict[UUID, AppointmentType])
    rows: dict[UUID, Appointment] = field(default_factory=dict[UUID, Appointment])
    lines: list[Move] = field(default_factory=list[Move])
    saved: dict[UUID, Settings] = field(default_factory=dict[UUID, Settings])
    locks: list[UUID] = field(default_factory=list[UUID])
    rules_by_id: dict[UUID, HoursRule] = field(default_factory=dict[UUID, HoursRule])
    exceptions_by_id: dict[UUID, HoursException] = field(default_factory=dict[UUID, HoursException])

    async def add_resource(self, resource: Resource) -> None:
        self.resources_by_id[resource.id] = resource

    async def get_resource(self, tenant_id: UUID, resource_id: UUID) -> Resource | None:
        found = self.resources_by_id.get(resource_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_resource(self, resource: Resource) -> None:
        self.resources_by_id[resource.id] = resource

    async def resources(
        self,
        tenant_id: UUID,
        *,
        branch_id: UUID | None,
        kind: ResourceKind | None,
        active_only: bool,
        limit: int,
        offset: int,
    ) -> tuple[list[Resource], int]:
        found = sorted(
            (
                r
                for r in self.resources_by_id.values()
                if r.tenant_id == tenant_id
                and (branch_id is None or r.branch_id == branch_id)
                and (kind is None or r.kind == kind)
                and (r.active or not active_only)
            ),
            key=lambda r: (r.name, r.id),
        )
        return found[offset : offset + limit], len(found)

    async def lock_resource(self, tenant_id: UUID, resource_id: UUID) -> None:
        self.locks.append(resource_id)

    async def week(self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID) -> list[Interval]:
        return list(self.weeks.get((tenant_id, owner, owner_id), []))

    async def replace_week(
        self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID, week: Sequence[Interval]
    ) -> None:
        self.weeks[(tenant_id, owner, owner_id)] = list(week)

    async def rules(self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID) -> list[HoursRule]:
        return sorted(
            (
                r
                for r in self.rules_by_id.values()
                if r.tenant_id == tenant_id and r.owner == owner and r.owner_id == owner_id
            ),
            key=lambda r: (r.starts_on, r.created_at),
        )

    async def get_rule(self, tenant_id: UUID, rule_id: UUID) -> HoursRule | None:
        found = self.rules_by_id.get(rule_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def add_rule(self, rule: HoursRule) -> None:
        self.rules_by_id[rule.id] = rule

    async def save_rule(self, rule: HoursRule) -> None:
        self.rules_by_id[rule.id] = rule

    async def exceptions(
        self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID, first: date, last: date
    ) -> list[HoursException]:
        return sorted(
            (
                e
                for e in self.exceptions_by_id.values()
                if e.tenant_id == tenant_id
                and e.owner == owner
                and e.owner_id == owner_id
                and first <= e.day <= last
            ),
            key=lambda e: e.created_at,
        )

    async def get_exception(self, tenant_id: UUID, exception_id: UUID) -> HoursException | None:
        found = self.exceptions_by_id.get(exception_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def add_exception(self, exception: HoursException) -> None:
        self.exceptions_by_id[exception.id] = exception

    async def save_exception(self, exception: HoursException) -> None:
        self.exceptions_by_id[exception.id] = exception

    async def add_block(self, block: Block) -> None:
        if block.series_id is not None and any(
            b.series_id == block.series_id and b.starts_at == block.starts_at
            for b in self.blocks_by_id.values()
        ):
            raise ConflictError("that year of the holiday is already there")
        self.blocks_by_id[block.id] = block

    async def get_block(self, tenant_id: UUID, block_id: UUID) -> Block | None:
        found = self.blocks_by_id.get(block_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_block(self, block: Block) -> None:
        self.blocks_by_id[block.id] = block

    async def blocks(
        self, tenant_id: UUID, starts: datetime, ends: datetime, *, active_only: bool
    ) -> list[Block]:
        return sorted(
            (
                b
                for b in self.blocks_by_id.values()
                if b.tenant_id == tenant_id
                and b.starts_at < ends
                and b.ends_at > starts
                and (b.active or not active_only)
            ),
            key=lambda b: b.starts_at,
        )

    async def yearly(self, tenant_id: UUID) -> list[Block]:
        return sorted(
            (
                b
                for b in self.blocks_by_id.values()
                if b.tenant_id == tenant_id and b.series_id is not None
            ),
            key=lambda b: b.starts_at,
        )

    async def add_type(self, kind: AppointmentType) -> None:
        if any(
            t.tenant_id == kind.tenant_id and t.code == kind.code for t in self.types_by_id.values()
        ):
            raise ConflictError(f"the code {kind.code} is already used")
        self.types_by_id[kind.id] = kind

    async def get_type(self, tenant_id: UUID, type_id: UUID) -> AppointmentType | None:
        found = self.types_by_id.get(type_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_type(self, kind: AppointmentType) -> None:
        self.types_by_id[kind.id] = kind

    async def types(self, tenant_id: UUID, *, active_only: bool) -> list[AppointmentType]:
        return sorted(
            (
                t
                for t in self.types_by_id.values()
                if t.tenant_id == tenant_id and (t.active or not active_only)
            ),
            key=lambda t: t.name,
        )

    def _guard(self, appointment: Appointment) -> None:
        if any(_clash(appointment, other) for other in self.rows.values()):
            raise ConflictError("that time is already taken; choose another")

    async def add_appointment(self, appointment: Appointment) -> None:
        self._guard(appointment)
        self.rows[appointment.id] = appointment

    async def get_appointment(self, tenant_id: UUID, appointment_id: UUID) -> Appointment | None:
        found = self.rows.get(appointment_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def lock_appointment(self, tenant_id: UUID, appointment_id: UUID) -> Appointment | None:
        return await self.get_appointment(tenant_id, appointment_id)

    async def save_appointment(self, appointment: Appointment) -> None:
        self._guard(appointment)
        self.rows[appointment.id] = appointment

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
    ) -> tuple[list[Appointment], int]:
        def keep(a: Appointment) -> bool:
            wanted = (
                (a.resource_id, resource_id),
                (a.branch_id, branch_id),
                (a.record_type, record_type),
                (a.record_id, record_id),
                (a.order_id, order_id),
                (a.contact_id, contact_id),
            )
            return (
                a.tenant_id == tenant_id
                and a.status in statuses
                and (starts is None or a.starts_at >= starts)
                and (ends is None or a.starts_at < ends)
                and (mode is None or a.mode == mode)
                and all(want is None or have == want for have, want in wanted)
            )

        found = sorted(
            (a for a in self.rows.values() if keep(a)), key=lambda a: (a.starts_at, a.id)
        )
        return found[offset : offset + limit], len(found)

    async def day_counts(
        self,
        tenant_id: UUID,
        *,
        starts: datetime,
        ends: datetime,
        time_zone: str,
        resource_id: UUID | None,
        branch_id: UUID | None,
    ) -> list[tuple[date, Status, int]]:
        where = zone(time_zone)
        counted: Counter[tuple[date, Status]] = Counter(
            (a.starts_at.astimezone(where).date(), a.status)
            for a in self.rows.values()
            if a.tenant_id == tenant_id
            and starts <= a.starts_at < ends
            and (resource_id is None or a.resource_id == resource_id)
            and (branch_id is None or a.branch_id == branch_id)
        )
        return sorted((day, status, n) for (day, status), n in counted.items())

    async def held(
        self, tenant_id: UUID, resource_ids: Sequence[UUID], starts: datetime, ends: datetime
    ) -> dict[UUID, list[Held]]:
        found: dict[UUID, list[Held]] = {}
        for a in self.rows.values():
            if (
                a.tenant_id == tenant_id
                and a.resource_id in resource_ids
                and a.resource_id is not None
                and a.held_until is not None
                and a.seat is not None
                and a.starts_at < ends
                and a.held_until > starts
            ):
                found.setdefault(a.resource_id, []).append((a.starts_at, a.held_until, a.seat))
        return found

    async def starts_between(
        self, tenant_id: UUID, record_type: str, starts: datetime, ends: datetime
    ) -> list[datetime]:
        return [
            a.starts_at
            for a in self.rows.values()
            if a.tenant_id == tenant_id
            and a.record_type == record_type
            and a.status not in ("cancelled", "no_show", "rescheduled")
            and starts <= a.starts_at < ends
        ]

    async def due_reminders(
        self, tenant_id: UUID, now: datetime, until: datetime
    ) -> list[Appointment]:
        return sorted(
            (
                a
                for a in self.rows.values()
                if a.tenant_id == tenant_id
                and a.status in ("booked", "confirmed")
                and a.notify
                and a.contact_id is not None
                and a.reminder_sent_at is None
                and now < a.starts_at <= until
            ),
            key=lambda a: a.starts_at,
        )

    async def unconfirmed(
        self, tenant_id: UUID, now: datetime, until: datetime
    ) -> list[Appointment]:
        return sorted(
            (
                a
                for a in self.rows.values()
                if a.tenant_id == tenant_id
                and a.status in ("requested", "booked")
                and a.alerted_at is None
                and now < a.starts_at <= until
            ),
            key=lambda a: a.starts_at,
        )

    async def add_move(self, move: Move) -> None:
        self.lines.append(move)

    async def moves(self, tenant_id: UUID, appointment_id: UUID) -> list[Move]:
        return [
            m for m in self.lines if m.tenant_id == tenant_id and m.appointment_id == appointment_id
        ]

    async def repoint_contact(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        for key, a in list(self.rows.items()):
            if a.tenant_id == tenant_id and a.contact_id == from_id:
                self.rows[key] = replace(a, contact_id=to_id)

    async def settings(self, tenant_id: UUID) -> Settings | None:
        return self.saved.get(tenant_id)

    async def save_settings(self, settings: Settings) -> None:
        self.saved[settings.tenant_id] = settings


@dataclass
class FixedBranches:
    zones: dict[UUID, str] = field(default_factory=dict[UUID, str])
    default: str = "America/Chicago"

    async def time_zone(self, tenant_id: UUID, branch_id: UUID) -> str | None:
        return self.zones.get(branch_id)

    async def default_zone(self, tenant_id: UUID) -> str:
        return self.default


@dataclass
class SentNotices:
    sent: list[tuple[UUID, NoticeKind]] = field(default_factory=list[tuple[UUID, NoticeKind]])

    async def send(self, appointment: Appointment, kind: NoticeKind) -> bool:
        self.sent.append((appointment.id, kind))
        return True


@dataclass
class RaisedItems:
    raised: list[tuple[UUID, str]] = field(default_factory=list[tuple[UUID, str]])

    async def raise_unconfirmed(self, appointment: Appointment, summary: str) -> None:
        self.raised.append((appointment.id, summary))


@dataclass
class MemoryRouteStore:
    routes_by_id: dict[UUID, Route] = field(default_factory=dict[UUID, Route])
    stops_by_id: dict[UUID, Stop] = field(default_factory=dict[UUID, Stop])
    kept: dict[tuple[UUID, UUID], Position] = field(
        default_factory=dict[tuple[UUID, UUID], Position]
    )

    async def add_route(self, route: Route) -> None:
        if any(
            r.tenant_id == route.tenant_id
            and r.resource_id == route.resource_id
            and r.day == route.day
            and r.status != "cancelled"
            for r in self.routes_by_id.values()
        ):
            raise ConflictError("that resource already has a route that day")
        self.routes_by_id[route.id] = route

    async def get_route(self, tenant_id: UUID, route_id: UUID) -> Route | None:
        found = self.routes_by_id.get(route_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def lock_route(self, tenant_id: UUID, route_id: UUID) -> Route | None:
        return await self.get_route(tenant_id, route_id)

    async def save_route(self, route: Route) -> None:
        self.routes_by_id[route.id] = route

    async def routes(
        self,
        tenant_id: UUID,
        *,
        day: date | None,
        resource_ids: Sequence[UUID] | None,
        statuses: Collection[RouteStatus],
    ) -> list[Route]:
        return sorted(
            (
                r
                for r in self.routes_by_id.values()
                if r.tenant_id == tenant_id
                and (day is None or r.day == day)
                and (resource_ids is None or r.resource_id in resource_ids)
                and r.status in statuses
            ),
            key=lambda r: (r.day, r.created_at),
        )

    async def stops(self, tenant_id: UUID, route_id: UUID) -> list[Stop]:
        return sorted(
            (
                s
                for s in self.stops_by_id.values()
                if s.tenant_id == tenant_id and s.route_id == route_id
            ),
            key=lambda s: (s.position, s.created_at),
        )

    async def get_stop(self, tenant_id: UUID, stop_id: UUID) -> Stop | None:
        found = self.stops_by_id.get(stop_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def add_stop(self, stop: Stop) -> None:
        if stop.appointment_id is not None and any(
            s.appointment_id == stop.appointment_id and s.live for s in self.stops_by_id.values()
        ):
            raise ConflictError("that appointment is already on a route")
        if stop.transfer_id is not None and any(
            s.transfer_id == stop.transfer_id and s.leg == stop.leg and s.open
            for s in self.stops_by_id.values()
        ):
            raise ConflictError("that transfer is already on a route")
        self.stops_by_id[stop.id] = stop

    async def transfer_stops_of(self, tenant_id: UUID, transfer_ids: Sequence[UUID]) -> list[Stop]:
        wanted = set(transfer_ids)
        return [
            s
            for s in self.stops_by_id.values()
            if s.tenant_id == tenant_id and s.transfer_id in wanted and s.live
        ]

    async def save_stop(self, stop: Stop) -> None:
        self.stops_by_id[stop.id] = stop

    async def live_stops_of(self, tenant_id: UUID, appointment_ids: Sequence[UUID]) -> list[Stop]:
        wanted = set(appointment_ids)
        return [
            s
            for s in self.stops_by_id.values()
            if s.tenant_id == tenant_id and s.appointment_id in wanted and s.live
        ]

    async def position(self, tenant_id: UUID, resource_id: UUID) -> Position | None:
        return self.kept.get((tenant_id, resource_id))

    async def positions(self, tenant_id: UUID) -> list[Position]:
        return [p for (t, _r), p in self.kept.items() if t == tenant_id]

    async def save_position(self, position: Position) -> None:
        self.kept[(position.tenant_id, position.resource_id)] = position

    async def forget_position(self, tenant_id: UUID, resource_id: UUID) -> None:
        self.kept.pop((tenant_id, resource_id), None)

    async def forget_positions_before(self, tenant_id: UUID, before: datetime) -> int:
        old = [k for k, p in self.kept.items() if k[0] == tenant_id and p.reported_at < before]
        for key in old:
            del self.kept[key]
        return len(old)


@dataclass
class FixedDepots:
    address: str = "1 Depot Road, Testville"

    async def start_address(self, tenant_id: UUID, branch_id: UUID | None) -> str:
        return self.address


@dataclass
class FixedDetails:
    numbers: dict[str, UUID] = field(default_factory=dict[str, UUID])

    async def facts(self, tenant_id: UUID, appointment: Appointment) -> StopFacts:
        return StopFacts(title="Test Person", phone="555-0100", order_number="")

    async def order_by_number(self, tenant_id: UUID, number: str) -> UUID | None:
        return self.numbers.get(number)


@dataclass
class KeptDeliveries:
    delivered_orders: list[tuple[UUID, UUID | None]] = field(
        default_factory=list[tuple[UUID, UUID | None]]
    )
    missed: list[tuple[UUID, str]] = field(default_factory=list[tuple[UUID, str]])

    async def delivered(
        self, tenant_id: UUID, order_id: UUID, *, proof_document_id: UUID | None, by: UUID
    ) -> None:
        self.delivered_orders.append((order_id, proof_document_id))

    async def not_delivered(
        self, tenant_id: UUID, appointment: Appointment, reason: str, *, by: UUID
    ) -> None:
        self.missed.append((appointment.id, reason))


@dataclass
class KeptPhotos:
    known_ids: set[UUID] = field(default_factory=set[UUID])
    photos: list[tuple[UUID, int, str]] = field(default_factory=list[tuple[UUID, int, str]])
    next_id: UUID = field(default_factory=lambda: UUID(int=99))

    async def keep_photo(
        self,
        tenant_id: UUID,
        appointment: Appointment,
        data: bytes,
        content_type: str,
        *,
        by: UUID,
    ) -> UUID:
        self.photos.append((appointment.id, len(data), content_type))
        self.known_ids.add(self.next_id)
        return self.next_id

    async def known(self, tenant_id: UUID, appointment: Appointment, document_id: UUID) -> bool:
        return document_id in self.known_ids


@dataclass
class MemoryTransfers:
    """Inventory's transfers in memory: requested, shipped, received, cancelled."""

    kept: dict[UUID, TransferFacts] = field(default_factory=dict[UUID, TransferFacts])
    raised: list[tuple[UUID, str]] = field(default_factory=list[tuple[UUID, str]])
    carried_by: list[str] = field(default_factory=list[str])

    def add(self, transfer: TransferFacts) -> TransferFacts:
        self.kept[transfer.id] = transfer
        return transfer

    async def open_transfers(self, tenant_id: UUID) -> list[TransferFacts]:
        return sorted(
            (t for t in self.kept.values() if t.status in ("requested", "shipped")),
            key=lambda t: t.requested_at,
        )

    async def transfer(self, tenant_id: UUID, transfer_id: UUID) -> TransferFacts | None:
        return self.kept.get(transfer_id)

    async def ship(
        self, tenant_id: UUID, transfer_id: UUID, *, by: UUID, carried_by: str
    ) -> TransferFacts:
        found = self.kept[transfer_id]
        if found.status != "requested":
            raise ConflictError("a transfer is shipped once")
        self.carried_by.append(carried_by)
        self.kept[transfer_id] = replace(found, status="shipped")
        return self.kept[transfer_id]

    async def receive(self, tenant_id: UUID, transfer_id: UUID, *, by: UUID) -> TransferFacts:
        found = self.kept[transfer_id]
        if found.status != "shipped":
            raise ConflictError("only a shipped transfer is received")
        self.kept[transfer_id] = replace(found, status="received")
        return self.kept[transfer_id]

    async def not_moved(self, tenant_id: UUID, transfer_id: UUID, reason: str, *, by: UUID) -> None:
        self.raised.append((transfer_id, reason))


@dataclass
class HeardNotices:
    heard: list[tuple[UUID, UUID, int, str]] = field(
        default_factory=list[tuple[UUID, UUID, int, str]]
    )

    async def route_changed(
        self, route: Route, user_id: UUID, stops: int, what: RouteNotice
    ) -> None:
        self.heard.append((route.id, user_id, stops, what))


@dataclass
class MemoryPushDevices:
    kept: dict[tuple[UUID, str], PushDevice] = field(
        default_factory=dict[tuple[UUID, str], PushDevice]
    )

    async def register(self, device: PushDevice, *, keep: int) -> PushDevice:
        key = (device.tenant_id, device.token)
        known = self.kept.get(key)
        self.kept[key] = (
            replace(known, user_id=device.user_id, last_seen_at=device.last_seen_at)
            if known is not None
            else device
        )
        mine = await self.devices(device.tenant_id, device.user_id)
        for old in mine[keep:]:
            del self.kept[(old.tenant_id, old.token)]
        return self.kept[key]

    async def devices(self, tenant_id: UUID, user_id: UUID) -> list[PushDevice]:
        return sorted(
            (d for d in self.kept.values() if d.tenant_id == tenant_id and d.user_id == user_id),
            key=lambda d: d.last_seen_at,
            reverse=True,
        )

    async def forget(self, tenant_id: UUID, token: str, *, user_id: UUID | None = None) -> bool:
        found = self.kept.get((tenant_id, token))
        if found is None or (user_id is not None and found.user_id != user_id):
            return False
        del self.kept[(tenant_id, token)]
        return True


@dataclass
class FixedAreas:
    by_zip: dict[str, list[TransferPlace]] = field(default_factory=dict[str, list[TransferPlace]])

    async def serving(self, tenant_id: UUID, postal_code: str) -> list[TransferPlace]:
        return self.by_zip.get(postal_code, [])


@dataclass
class MovedOrders:
    events: list[tuple[UUID, str, str]] = field(default_factory=list[tuple[UUID, str, str]])

    async def appointment_event(self, appointment: Appointment, event: str, to: str) -> None:
        self.events.append((appointment.id, event, to))
