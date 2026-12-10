"""Routes: the deliveries waiting for a day and a technician, a technician's day in the
order a person sets, the optimiser's proposal, suggestions of who could take an
appointment, the technician's own day on the phone, and their last position.

Every appointment move goes through `SchedulingService` (book, assign, reassign, move),
so its history, seats and order events stay in one place. Maps and drive times come
through the `Geocoder` and `RoutingProvider` ports, a fleet's planned routes through the
`RouteFeed` port; each is a local fake on a developer's machine and none elsewhere, and
without one the work that needs it answers "not connected" while the rest goes on. An
address is sent to the geocoder only when a person asks for drive times or the
optimiser; no point is kept.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
from typing import Literal
from uuid import UUID, uuid4

from connect.integrations.ports import (
    Geocoder,
    GeoPoint,
    MapBox,
    MapPictures,
    NotConnected,
    OutsideSystemError,
    RouteFeed,
    RoutingProvider,
)
from connect.modules.scheduling.application.ports import (
    Deliveries,
    Depots,
    ProofFiles,
    PushDevices,
    RouteNotices,
    RouteStore,
    ServiceAreas,
    StopDetails,
    StopFacts,
    TransferFacts,
    TransferPlace,
    Transfers,
)
from connect.modules.scheduling.application.service import MAX_PAGE, SchedulingService
from connect.modules.scheduling.domain.appointments import LIVE, Appointment, Booker
from connect.modules.scheduling.domain.calendar import Resource, zone
from connect.modules.scheduling.domain.routes import (
    ENDED_STOP,
    MAX_DEVICES,
    MAX_STOPS,
    POSITION_KEPT,
    TRANSFER_STOP_MINUTES,
    Position,
    PushDevice,
    Route,
    RouteNotice,
    Stop,
    Suggestion,
    TransferLeg,
    arrivals,
    best_order,
    check_order,
    check_position,
    check_push_token,
    clean_note,
    moved,
    pairs_kept,
    path_minutes,
    push_platform_of,
    rank,
    reason_of,
    score,
    straight_km,
    zip_of,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow

MAX_PHOTO = 8 * 1024 * 1024
PHOTO_TYPES = ("image/jpeg", "image/png", "image/webp", "image/heic")


@dataclass(frozen=True, slots=True)
class StopView:
    stop: Stop
    appointment: Appointment | None
    """None for a transfer stop."""
    facts: StopFacts
    transfer: TransferFacts | None = None
    """The transfer a pickup or drop carries, when inventory is connected."""

    @property
    def address(self) -> str:
        """Where the stop is: the appointment's address, or the transfer leg's place."""
        if self.appointment is not None:
            return self.appointment.address
        if self.transfer is None:
            return ""
        place = self.transfer.source if self.stop.leg == "pickup" else self.transfer.destination
        return place.address


@dataclass(frozen=True, slots=True)
class RouteView:
    route: Route
    resource: Resource
    stops: tuple[StopView, ...]
    """Live stops, by position."""
    drive_minutes: int | None
    """The whole drive, when every leg is known."""


@dataclass(frozen=True, slots=True)
class Proposal:
    """The optimiser's order for a route's stops: a proposal a person takes or leaves."""

    route_id: UUID
    stop_ids: tuple[UUID, ...]
    minutes_now: int
    minutes_proposed: int
    not_placed: tuple[UUID, ...]
    """Stops whose address could not be found: kept at the end in their order."""


@dataclass(frozen=True, slots=True)
class FeedLine:
    route_ref: str
    order_reference: str
    done: bool
    message: str


class RouteService:
    def __init__(
        self,
        store: RouteStore,
        scheduling: SchedulingService,
        *,
        depots: Depots | None = None,
        details: StopDetails | None = None,
        deliveries: Deliveries | None = None,
        proofs: ProofFiles | None = None,
        geocoder: Geocoder | None = None,
        routing: RoutingProvider | None = None,
        feed: RouteFeed | None = None,
        feed_for: Callable[[UUID], RouteFeed | None] | None = None,
        transfers: Transfers | None = None,
        notices: RouteNotices | None = None,
        devices: PushDevices | None = None,
        areas: ServiceAreas | None = None,
        pictures: MapPictures | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._scheduling = scheduling
        self._depots = depots
        self._details = details
        self._deliveries = deliveries
        self._proofs = proofs
        self._geocoder = geocoder
        self._routing = routing
        self._feed = feed
        self._feed_for = feed_for
        """The organization's own fleet account, when the host reads one per client."""
        self._transfers = transfers
        self._notices = notices
        self._devices = devices
        self._areas = areas
        self._pictures = pictures
        self._now = now
        self._new_id = new_id

    def _need_transfers(self) -> Transfers:
        if self._transfers is None:
            raise ServiceUnavailableError("inventory transfers are not connected")
        return self._transfers

    async def _notify(self, route: Route, what: RouteNotice) -> None:
        """Tell the route's technician (the person its resource is), when there is one."""
        if self._notices is None:
            return
        resource = await self._scheduling.resource(route.tenant_id, route.resource_id)
        if resource.user_id is None:
            return
        live = [s for s in await self._store.stops(route.tenant_id, route.id) if s.live]
        await self._notices.route_changed(route, resource.user_id, len(live), what)

    # ---- the queue ------------------------------------------------------------------------

    async def _day_range(
        self, tenant_id: UUID, day: date, branch_id: UUID | None
    ) -> tuple[datetime, datetime]:
        where = zone(await self._scheduling.zone_of(tenant_id, branch_id))
        start = datetime.combine(day, time(0), where).astimezone(UTC)
        return start, datetime.combine(day + timedelta(days=1), time(0), where).astimezone(UTC)

    async def queue(
        self, tenant_id: UUID, day: date, *, branch_id: UUID | None = None
    ) -> list[Appointment]:
        """Deliveries and pickups of the day still to happen and on no route: waiting for a
        technician, or booked with one but not yet in an order."""
        starts, ends = await self._day_range(tenant_id, day, branch_id)
        found: list[Appointment] = []
        offset = 0
        while True:
            page, total = await self._scheduling.page(
                tenant_id,
                starts=starts,
                ends=ends,
                branch_id=branch_id,
                mode="delivery",
                limit=MAX_PAGE,
                offset=offset,
            )
            found += [a for a in page if a.status in LIVE]
            offset += MAX_PAGE
            if offset >= total or offset >= 2000:
                break
        on_routes = {
            s.appointment_id
            for s in await self._store.live_stops_of(tenant_id, [a.id for a in found])
        }
        return [a for a in found if a.id not in on_routes]

    async def today(
        self, tenant_id: UUID, day: date, *, branch_id: UUID | None = None
    ) -> list[tuple[Appointment, Stop | None]]:
        """Every delivery and pickup of the day, whatever its status, with its stop when it
        is on a route: the same-day delivery list."""
        starts, ends = await self._day_range(tenant_id, day, branch_id)
        found, _total = await self._scheduling.page(
            tenant_id,
            starts=starts,
            ends=ends,
            branch_id=branch_id,
            mode="delivery",
            limit=MAX_PAGE,
        )
        stops = {
            s.appointment_id: s
            for s in await self._store.live_stops_of(tenant_id, [a.id for a in found])
        }
        return [(a, stops.get(a.id)) for a in found]

    async def served_from(
        self, tenant_id: UUID, appointments: Sequence[Appointment]
    ) -> dict[UUID, list[TransferPlace]]:
        """For each appointment, the stock locations that serve its ZIP code, best first:
        a suggestion of which warehouse or branch it goes out from. Nothing is chosen."""
        if self._areas is None:
            return {}
        by_zip: dict[str, list[TransferPlace]] = {}
        out: dict[UUID, list[TransferPlace]] = {}
        for appointment in appointments:
            code = zip_of(appointment.address)
            if not code:
                continue
            if code not in by_zip:
                try:
                    by_zip[code] = await self._areas.serving(tenant_id, code)
                except ValidationError:
                    by_zip[code] = []
            if by_zip[code]:
                out[appointment.id] = by_zip[code]
        return out

    async def transfer_queue(
        self, tenant_id: UUID, *, branch_id: UUID | None = None
    ) -> list[TransferFacts]:
        """Inventory transfers waiting to be carried: requested (to pick up) or shipped (to
        drop off), with no pickup or drop still to do on a route, oldest first. A transfer
        has no day of its own, so it waits in every day's queue until it is put on one."""
        if self._transfers is None:
            return []
        found = [
            t
            for t in await self._transfers.open_transfers(tenant_id)
            if branch_id is None or branch_id in (t.source.branch_id, t.destination.branch_id)
        ]
        busy = {
            s.transfer_id
            for s in await self._store.transfer_stops_of(tenant_id, [t.id for t in found])
            if s.open
        }
        return [t for t in found if t.id not in busy]

    # ---- routes ---------------------------------------------------------------------------

    async def _route(self, tenant_id: UUID, route_id: UUID, *, lock: bool = False) -> Route:
        found = await (self._store.lock_route if lock else self._store.get_route)(
            tenant_id, route_id
        )
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("route not found")
        return found

    async def routes(
        self, tenant_id: UUID, day: date, *, branch_id: UUID | None = None
    ) -> list[RouteView]:
        found = await self._store.routes(
            tenant_id, day=day, resource_ids=None, statuses=("planned", "started", "finished")
        )
        views = [await self._view(r) for r in found]
        return [v for v in views if branch_id is None or v.route.branch_id in (None, branch_id)]

    async def route(self, tenant_id: UUID, route_id: UUID) -> RouteView:
        return await self._view(await self._route(tenant_id, route_id))

    async def _view(self, route: Route) -> RouteView:
        resource = await self._scheduling.resource(route.tenant_id, route.resource_id)
        stops = [s for s in await self._store.stops(route.tenant_id, route.id) if s.live]
        views = [await self._stop_view(stop) for stop in stops]
        legs = [s.drive_minutes for s in stops]
        total = sum(m for m in legs if m is not None) if legs and None not in legs else None
        return RouteView(route, resource, tuple(views), total)

    async def plan(self, tenant_id: UUID, by: UUID, day: date, resource_id: UUID) -> Route:
        """A route for a resource's day. One open route per resource and day."""
        resource = await self._scheduling.resource(tenant_id, resource_id)
        if not resource.active:
            raise ValidationError("that resource is switched off")
        if resource.kind == "room":
            raise ValidationError("a room does not drive a route")
        existing = await self._store.routes(
            tenant_id,
            day=day,
            resource_ids=[resource_id],
            statuses=("planned", "started", "finished"),
        )
        if existing:
            raise ConflictError(f"{resource.name} already has a route that day")
        now = self._now()
        route = Route(
            id=self._new_id(),
            tenant_id=tenant_id,
            day=day,
            resource_id=resource_id,
            branch_id=resource.branch_id,
            status="planned",
            created_at=now,
            updated_at=now,
            created_by=by,
        )
        await self._store.add_route(route)
        return route

    async def cancel(self, tenant_id: UUID, by: UUID, route_id: UUID) -> Route:
        """A planned route is cancelled once every stop is taken off it."""
        route = await self._route(tenant_id, route_id, lock=True)
        if route.status != "planned":
            raise ConflictError("only a planned route is cancelled")
        every = await self._store.stops(tenant_id, route_id)
        if any(s.live for s in every):
            raise ConflictError("take every stop off the route first")
        cancelled = replace(route, status="cancelled", updated_at=self._now())
        await self._store.save_route(cancelled)
        if every:
            await self._notify(cancelled, "cancelled")
        return cancelled

    async def add_stops(
        self, tenant_id: UUID, by: UUID, route_id: UUID, appointment_ids: Sequence[UUID]
    ) -> RouteView:
        """Put deliveries of the route's day on it, at the end. A request is booked with the
        route's resource and one booked with another is given to it (each a history line);
        a time the resource cannot take is refused with the reason."""
        route = await self._route(tenant_id, route_id, lock=True)
        if not route.open:
            raise ConflictError("the route is finished")
        stops = await self._store.stops(tenant_id, route_id)
        live = [s for s in stops if s.live]
        if len(live) + len(appointment_ids) > MAX_STOPS:
            raise ValidationError(f"a route has at most {MAX_STOPS} stops")
        position = max((s.position for s in stops), default=0)
        person = Booker(origin="person", user_id=by)
        for appointment_id in dict.fromkeys(appointment_ids):
            appointment = await self._scheduling.appointment(tenant_id, appointment_id)
            if appointment.mode != "delivery":
                raise ValidationError("only a delivery or a pickup goes on a route")
            if appointment.status not in LIVE:
                raise ConflictError("that appointment is no longer to happen")
            local = appointment.starts_at.astimezone(zone(appointment.time_zone)).date()
            if local != route.day:
                raise ValidationError("that appointment is on another day")
            if await self._store.live_stops_of(tenant_id, [appointment_id]):
                raise ConflictError("that appointment is already on a route")
            if appointment.resource_id is None:
                await self._scheduling.assign(tenant_id, appointment_id, route.resource_id, person)
            elif appointment.resource_id != route.resource_id:
                await self._scheduling.reassign(
                    tenant_id, appointment_id, route.resource_id, person, "Put on a route"
                )
            position += 1
            now = self._now()
            await self._store.add_stop(
                Stop(
                    id=self._new_id(),
                    tenant_id=tenant_id,
                    route_id=route_id,
                    appointment_id=appointment_id,
                    position=position,
                    status="waiting",
                    created_at=now,
                    updated_at=now,
                    by_user=by,
                )
            )
        await self._store.save_route(replace(route, updated_at=self._now()))
        await self._notify(route, "changed" if live else "assigned")
        return await self.route(tenant_id, route_id)

    async def add_transfers(
        self, tenant_id: UUID, by: UUID, route_id: UUID, transfer_ids: Sequence[UUID]
    ) -> RouteView:
        """Put inventory transfers on a route, at the end: a requested transfer as a pickup
        at its source and a drop at its destination, a shipped one (already picked up) as
        a drop only. A transfer with a pickup or drop still to do on a route is refused."""
        transfers = self._need_transfers()
        route = await self._route(tenant_id, route_id, lock=True)
        if not route.open:
            raise ConflictError("the route is finished")
        stops = await self._store.stops(tenant_id, route_id)
        live = [s for s in stops if s.live]
        position = max((s.position for s in stops), default=0)
        planned: list[tuple[UUID, TransferLeg]] = []
        for transfer_id in dict.fromkeys(transfer_ids):
            found = await transfers.transfer(tenant_id, transfer_id)
            if found is None:
                raise NotFoundError("transfer not found")
            if found.status not in ("requested", "shipped"):
                raise ConflictError(f"transfer {found.number} is already {found.status}")
            if any(s.open for s in await self._store.transfer_stops_of(tenant_id, [found.id])):
                raise ConflictError(f"transfer {found.number} is already on a route")
            if found.status == "requested":
                planned.append((found.id, "pickup"))
            planned.append((found.id, "drop"))
        if len(live) + len(planned) > MAX_STOPS:
            raise ValidationError(f"a route has at most {MAX_STOPS} stops")
        for transfer_id, leg in planned:
            position += 1
            now = self._now()
            await self._store.add_stop(
                Stop(
                    id=self._new_id(),
                    tenant_id=tenant_id,
                    route_id=route_id,
                    appointment_id=None,
                    transfer_id=transfer_id,
                    leg=leg,
                    position=position,
                    status="waiting",
                    created_at=now,
                    updated_at=now,
                    by_user=by,
                )
            )
        await self._store.save_route(replace(route, updated_at=self._now()))
        await self._notify(route, "changed" if live else "assigned")
        return await self.route(tenant_id, route_id)

    async def remove_stop(self, tenant_id: UUID, by: UUID, stop_id: UUID) -> RouteView:
        """A stop still waiting comes off its route; its appointment stays booked with the
        resource, back in the queue. A transfer's pickup and drop come off together while
        both are waiting; the transfer goes back to the queue."""
        stop = await self._stop(tenant_id, stop_id)
        route = await self._route(tenant_id, stop.route_id, lock=True)
        if stop.status != "waiting":
            raise ConflictError("a stop already reached stays on the route")
        going = [stop]
        if stop.transfer_id is not None:
            partner = [
                s
                for s in await self._store.stops(tenant_id, route.id)
                if s.transfer_id == stop.transfer_id and s.id != stop.id and s.live
            ]
            if any(s.status != "waiting" for s in partner) and stop.leg == "pickup":
                raise ConflictError("the drop of this transfer is already reached")
            going += [s for s in partner if s.status == "waiting"]
        for leaving in going:
            await self._store.save_stop(
                replace(leaving, status="removed", updated_at=self._now(), by_user=by)
            )
        await self._renumber(route)
        await self._notify(route, "changed")
        return await self.route(tenant_id, route.id)

    async def _stop(self, tenant_id: UUID, stop_id: UUID) -> Stop:
        found = await self._store.get_stop(tenant_id, stop_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("stop not found")
        return found

    async def _renumber(self, route: Route, order: Sequence[Stop] | None = None) -> None:
        live = (
            list(order)
            if order is not None
            else [s for s in await self._store.stops(route.tenant_id, route.id) if s.live]
        )
        for number, stop in enumerate(live, start=1):
            if stop.position != number:
                await self._store.save_stop(replace(stop, position=number, updated_at=self._now()))

    async def set_order(
        self, tenant_id: UUID, by: UUID, route_id: UUID, stop_ids: Sequence[UUID]
    ) -> RouteView:
        """The stops in the order a person set. The drive times are worked out again when a
        map is connected."""
        route = await self._route(tenant_id, route_id, lock=True)
        if not route.open:
            raise ConflictError("the route is finished")
        ordered = check_order(await self._store.stops(tenant_id, route_id), stop_ids)
        await self._renumber(route, ordered)
        await self._store.save_route(replace(route, updated_at=self._now()))
        await self._notify(route, "changed")
        return await self.route(tenant_id, route_id)

    async def move_stop(
        self, tenant_id: UUID, by: UUID, stop_id: UUID, direction: Literal["up", "down"]
    ) -> RouteView:
        """One stop one place up or down: the keyboard's way of ordering a route."""
        stop = await self._stop(tenant_id, stop_id)
        live = [s for s in await self._store.stops(tenant_id, stop.route_id) if s.live]
        return await self.set_order(
            tenant_id, by, stop.route_id, moved([s.id for s in live], stop_id, direction)
        )

    # ---- maps -----------------------------------------------------------------------------

    def _maps(self) -> tuple[Geocoder, RoutingProvider]:
        if self._geocoder is None or self._routing is None:
            raise ServiceUnavailableError("no map provider is connected")
        return self._geocoder, self._routing

    async def _points(
        self, route: Route, stops: Sequence[StopView]
    ) -> tuple[GeoPoint | None, list[GeoPoint | None]]:
        geocoder, _routing = self._maps()
        start_address = (
            await self._depots.start_address(route.tenant_id, route.branch_id)
            if self._depots
            else ""
        )
        try:
            start = geocoder.locate(start_address) if start_address else None
            points = [geocoder.locate(v.address) if v.address else None for v in stops]
        except NotConnected as error:
            raise ServiceUnavailableError("the map provider is not set up") from error
        except OutsideSystemError as error:
            raise ServiceUnavailableError("the map provider did not answer; try again") from error
        return start, points

    def map_picture(self, box: MapBox, *, width: int, height: int) -> tuple[bytes, str]:
        """A picture of a part of the map to draw the technicians on. Only the box goes
        to the map provider."""
        if not (-90 <= box.south < box.north <= 90 and -180 <= box.west < box.east <= 180):
            raise ValidationError("the map box's edges are out of order or off the map")
        if not (50 <= width <= 2000 and 50 <= height <= 2000):
            raise ValidationError("a map picture is 50 to 2000 pixels each way")
        if self._pictures is None:
            raise ServiceUnavailableError("no map provider is connected")
        try:
            return self._pictures.picture(box, width=width, height=height)
        except NotConnected as error:
            raise ServiceUnavailableError("the map provider is not set up") from error
        except OutsideSystemError as error:
            raise ServiceUnavailableError("the map provider did not answer; try again") from error

    def _matrix(self, points: Sequence[GeoPoint]) -> Sequence[Sequence[int]]:
        _geocoder, routing = self._maps()
        try:
            return routing.drive_minutes(points)
        except NotConnected as error:
            raise ServiceUnavailableError("the routing provider is not set up") from error
        except OutsideSystemError as error:
            raise ServiceUnavailableError(
                "the routing provider did not answer; try again"
            ) from error

    async def times(self, tenant_id: UUID, by: UUID, route_id: UUID) -> RouteView:
        """Work out each leg's drive and when each stop is reached, in the order set. A stop
        whose address cannot be found, and every stop after it, has no time."""
        route = await self._route(tenant_id, route_id, lock=True)
        view = await self._view(route)
        start, points = await self._points(route, view.stops)
        chain: list[GeoPoint | None] = [start, *points]
        drives: list[int | None] = []
        for here, there in pairwise(chain):
            if there is None:
                drives.append(None)
            elif here is None:
                drives.append(0 if not drives else None)
            else:
                drives.append(self._matrix([here, there])[0][1])
        first = await self._leave_at(route, view.stops, drives)
        windows = [
            (
                v.appointment.starts_at,
                int((v.appointment.ends_at - v.appointment.starts_at).total_seconds() // 60),
            )
            if v.appointment is not None
            else (first, TRANSFER_STOP_MINUTES)
            for v in view.stops
        ]
        times = arrivals(first, windows, drives)
        for v, drive, arrive in zip(view.stops, drives, times, strict=True):
            await self._store.save_stop(
                replace(v.stop, drive_minutes=drive, arrive_by=arrive, updated_at=self._now())
            )
        return await self.route(tenant_id, route_id)

    async def _leave_at(
        self, route: Route, stops: Sequence[StopView], drives: Sequence[int | None]
    ) -> datetime:
        """When the route leaves its start: in time for the first booked appointment (less
        the drives and transfer stops before it), else 8:00 on the route's day."""
        spent = 0
        for view, drive in zip(stops, drives, strict=True):
            spent += drive or 0
            if view.appointment is not None:
                return view.appointment.starts_at - timedelta(minutes=spent)
            spent += TRANSFER_STOP_MINUTES
        where = zone(await self._scheduling.zone_of(route.tenant_id, route.branch_id))
        return datetime.combine(route.day, time(8), where).astimezone(UTC)

    async def proposal(self, tenant_id: UUID, route_id: UUID) -> Proposal:
        """The optimiser's order by drive time from the route's start. Stops already reached
        keep their places; nothing is saved."""
        route = await self._route(tenant_id, route_id)
        view = await self._view(route)
        start, points = await self._points(route, view.stops)
        reached = [v for v in view.stops if v.stop.status != "waiting"]
        waiting = [v for v in view.stops if v.stop.status == "waiting"]
        placed = [
            (v, p)
            for v, p in zip(view.stops, points, strict=True)
            if v.stop.status == "waiting" and p is not None
        ]
        missing = tuple(
            v.stop.id
            for v, p in zip(view.stops, points, strict=True)
            if v.stop.status == "waiting" and p is None
        )
        origin = start
        if reached:
            last_point = points[len(reached) - 1]
            origin = last_point or start
        if origin is None and placed:
            origin = placed[0][1]
        if origin is None or not placed:
            ids = tuple(v.stop.id for v in view.stops)
            return Proposal(route.id, ids, 0, 0, missing)
        matrix = self._matrix([origin, *[p for _v, p in placed]])
        now_order = list(range(1, len(placed) + 1))
        best = best_order(matrix)
        ids = pairs_kept(
            [v.stop.id for v in reached]
            + [placed[i - 1][0].stop.id for i in best]
            + [v.stop.id for v in waiting if v.stop.id in missing],
            [v.stop for v in view.stops],
        )
        index = {v.stop.id: at for at, (v, _p) in enumerate(placed, start=1)}
        return Proposal(
            route.id,
            tuple(ids),
            path_minutes(matrix, now_order),
            path_minutes(matrix, [index[i] for i in ids if i in index]),
            missing,
        )

    async def take_proposal(
        self, tenant_id: UUID, by: UUID, route_id: UUID, stop_ids: Sequence[UUID]
    ) -> RouteView:
        """A person takes the optimiser's order (or one they changed from it)."""
        view = await self.set_order(tenant_id, by, route_id, stop_ids)
        route = await self._route(tenant_id, route_id, lock=True)
        await self._store.save_route(replace(route, optimized_at=self._now()))
        try:
            return await self.times(tenant_id, by, route_id)
        except ServiceUnavailableError:
            return view

    # ---- who could take it ----------------------------------------------------------------

    async def suggest(self, tenant_id: UUID, appointment_id: UUID) -> list[Suggestion]:
        """The resources free at the appointment's time, best first: its branch, how light
        their day is and, with a map, how near their nearest stop that day (or their
        start) is. Nothing is booked; a person confirms one."""
        appointment, found = await self._scheduling.candidates(tenant_id, appointment_id)
        target: GeoPoint | None = None
        if self._geocoder is not None and self._routing is not None and appointment.address:
            try:
                target = self._geocoder.locate(appointment.address)
            except OutsideSystemError:
                target = None
        day = appointment.starts_at.astimezone(zone(appointment.time_zone)).date()
        out: list[Suggestion] = []
        for resource, load in found:
            distance = await self._nearest(resource, day, target) if target is not None else None
            value, reasons = score(
                same_branch=appointment.branch_id is not None
                and resource.branch_id == appointment.branch_id,
                booked_minutes=load.held_minutes,
                working_minutes=load.working_minutes * load.capacity,
                distance_km=distance,
            )
            out.append(
                Suggestion(resource.id, resource.name, value, reasons, load.held_minutes, distance)
            )
        return rank(out)

    async def _nearest(self, resource: Resource, day: date, target: GeoPoint) -> float | None:
        assert self._geocoder is not None
        routes = await self._store.routes(
            resource.tenant_id, day=day, resource_ids=[resource.id], statuses=("planned", "started")
        )
        addresses: list[str] = []
        for route in routes:
            for stop in await self._store.stops(resource.tenant_id, route.id):
                if stop.live and stop.appointment_id is not None:
                    appointment = await self._scheduling.appointment(
                        resource.tenant_id, stop.appointment_id
                    )
                    if appointment.address:
                        addresses.append(appointment.address)
        if self._depots is not None:
            start = await self._depots.start_address(resource.tenant_id, resource.branch_id)
            if start:
                addresses.append(start)
        best: float | None = None
        for address in addresses:
            try:
                point = self._geocoder.locate(address)
            except OutsideSystemError:
                point = None
            if point is not None:
                km = straight_km(
                    (point.latitude, point.longitude), (target.latitude, target.longitude)
                )
                best = km if best is None else min(best, km)
        return best

    # ---- the route feed -------------------------------------------------------------------

    async def import_feed(self, tenant_id: UUID, by: UUID, day: date) -> list[FeedLine]:
        """Bring in a fleet system's planned routes for a day: each route to the resource
        with its driver's route feed id, each stop to its order's delivery that day, in the
        feed's order. A stop that does not match is named with why and left for a person;
        nothing else changes."""
        feed = self._feed_for(tenant_id) if self._feed_for is not None else self._feed
        if feed is None:
            raise ServiceUnavailableError("no route feed is connected")
        if self._details is None:
            raise ServiceUnavailableError("orders are not connected")
        try:
            feed_routes = feed.routes(day=day)
        except NotConnected as error:
            raise ServiceUnavailableError(
                "the route feed is not set up for your organization"
            ) from error
        except OutsideSystemError as error:
            raise ServiceUnavailableError("the route feed did not answer; try again") from error
        resources, _total = await self._scheduling.resources(
            tenant_id, active_only=True, limit=MAX_PAGE
        )
        by_ref = {r.feed_ref: r for r in resources if r.feed_ref}
        lines: list[FeedLine] = []
        for feed_route in feed_routes:
            resource = by_ref.get(feed_route.driver_ref)
            if resource is None:
                lines.append(
                    FeedLine(
                        feed_route.route_ref,
                        "",
                        False,
                        "no resource has that driver's route feed id",
                    )
                )
                continue
            existing = await self._store.routes(
                tenant_id, day=day, resource_ids=[resource.id], statuses=("planned", "started")
            )
            route = existing[0] if existing else await self.plan(tenant_id, by, day, resource.id)
            if not existing:
                route = replace(route, source="feed", feed_ref=feed_route.route_ref[:60])
                await self._store.save_route(route)
            for feed_stop in sorted(feed_route.stops, key=lambda s: s.sequence):
                lines.append(
                    await self._feed_stop(
                        tenant_id, by, route, feed_route.route_ref, feed_stop.order_reference, day
                    )
                )
        return lines

    async def _feed_stop(
        self, tenant_id: UUID, by: UUID, route: Route, route_ref: str, number: str, day: date
    ) -> FeedLine:
        assert self._details is not None
        order_id = await self._details.order_by_number(tenant_id, number)
        if order_id is None:
            return FeedLine(route_ref, number, False, "no order has that number")
        starts, ends = await self._day_range(tenant_id, day, route.branch_id)
        found, _total = await self._scheduling.page(
            tenant_id, starts=starts, ends=ends, order_id=order_id, mode="delivery", limit=MAX_PAGE
        )
        live = [a for a in found if a.status in LIVE]
        if not live:
            return FeedLine(route_ref, number, False, "the order has no delivery booked that day")
        if await self._store.live_stops_of(tenant_id, [live[0].id]):
            return FeedLine(route_ref, number, True, "already on a route")
        try:
            await self.add_stops(tenant_id, by, route.id, [live[0].id])
        except (ConflictError, ValidationError) as error:
            return FeedLine(route_ref, number, False, str(error))
        return FeedLine(route_ref, number, True, "put on the route")

    # ---- the technician's day -------------------------------------------------------------

    async def _mine(self, tenant_id: UUID, user_id: UUID) -> list[Resource]:
        resources, _total = await self._scheduling.resources(
            tenant_id, kind="person", active_only=True, limit=MAX_PAGE
        )
        mine = [r for r in resources if r.user_id == user_id]
        vehicles, _total = await self._scheduling.resources(
            tenant_id, kind="vehicle", active_only=True, limit=MAX_PAGE
        )
        return mine + [v for v in vehicles if v.user_id == user_id]

    async def my_routes(self, tenant_id: UUID, user_id: UUID, day: date) -> list[RouteView]:
        """The signed-in person's routes of the day: those of the resource that is them."""
        mine = await self._mine(tenant_id, user_id)
        if not mine:
            return []
        found = await self._store.routes(
            tenant_id,
            day=day,
            resource_ids=[r.id for r in mine],
            statuses=("planned", "started", "finished"),
        )
        return [await self._view(r) for r in found]

    async def _my_route(self, tenant_id: UUID, user_id: UUID, route_id: UUID) -> Route:
        route = await self._route(tenant_id, route_id, lock=True)
        resource = await self._scheduling.resource(tenant_id, route.resource_id)
        if resource.user_id != user_id:
            raise PermissionDeniedError("that route is someone else's")
        return route

    async def _my_stop(
        self, tenant_id: UUID, user_id: UUID, stop_id: UUID
    ) -> tuple[Route, Stop, Appointment | None]:
        stop = await self._stop(tenant_id, stop_id)
        route = await self._my_route(tenant_id, user_id, stop.route_id)
        if not stop.live:
            raise ConflictError("that stop is no longer on the route")
        if stop.appointment_id is None:
            return route, stop, None
        appointment = await self._scheduling.appointment(tenant_id, stop.appointment_id)
        return route, stop, appointment

    async def start(self, tenant_id: UUID, user_id: UUID, route_id: UUID) -> RouteView:
        route = await self._my_route(tenant_id, user_id, route_id)
        if route.status != "planned":
            raise ConflictError("the route is already started or finished")
        now = self._now()
        await self._store.save_route(
            replace(route, status="started", started_at=now, updated_at=now)
        )
        return await self.route(tenant_id, route_id)

    async def finish(self, tenant_id: UUID, user_id: UUID, route_id: UUID) -> RouteView:
        """The day is over: the route is finished and the last position is forgotten. A stop
        still waiting stays as it is for a person to book again."""
        route = await self._my_route(tenant_id, user_id, route_id)
        if route.status != "started":
            raise ConflictError("only a started route is finished")
        now = self._now()
        await self._store.save_route(
            replace(route, status="finished", finished_at=now, updated_at=now)
        )
        await self._store.forget_position(tenant_id, route.resource_id)
        return await self.route(tenant_id, route_id)

    async def _started(self, tenant_id: UUID, route: Route) -> Route:
        if route.status == "planned":
            now = self._now()
            route = replace(route, status="started", started_at=now, updated_at=now)
            await self._store.save_route(route)
        if route.status != "started":
            raise ConflictError("the route is finished")
        return route

    async def arrived(self, tenant_id: UUID, user_id: UUID, stop_id: UUID) -> StopView:
        route, stop, appointment = await self._my_stop(tenant_id, user_id, stop_id)
        await self._started(tenant_id, route)
        if stop.status != "waiting":
            raise ConflictError("that stop is already reached")
        if appointment is not None and appointment.status in ("booked", "confirmed"):
            await self._scheduling.move(
                tenant_id, appointment.id, "en_route", Booker(origin="person", user_id=user_id)
            )
        kept = replace(
            stop, status="arrived", arrived_at=self._now(), updated_at=self._now(), by_user=user_id
        )
        await self._store.save_stop(kept)
        return await self._stop_view(kept)

    async def _stop_view(self, stop: Stop) -> StopView:
        if stop.appointment_id is None:
            transfer = (
                await self._transfers.transfer(stop.tenant_id, stop.transfer_id)
                if self._transfers is not None and stop.transfer_id is not None
                else None
            )
            return StopView(stop, None, StopFacts(), transfer)
        appointment = await self._scheduling.appointment(stop.tenant_id, stop.appointment_id)
        facts = (
            await self._details.facts(stop.tenant_id, appointment) if self._details else StopFacts()
        )
        return StopView(stop, appointment, facts)

    async def delivered(
        self,
        tenant_id: UUID,
        user_id: UUID,
        stop_id: UUID,
        *,
        proof_document_id: UUID | None = None,
        note: str = "",
    ) -> StopView:
        """The stop is delivered: the appointment is done, and its order is delivered with
        the signed ticket as proof (its stock leaves)."""
        route, stop, appointment = await self._my_stop(tenant_id, user_id, stop_id)
        route = await self._started(tenant_id, route)
        if stop.status in ENDED_STOP:
            raise ConflictError("that stop is already finished")
        if appointment is None:
            if proof_document_id is not None:
                raise ValidationError("a transfer has no delivery ticket to sign")
            return await self._carried(route, stop, user_id, clean_note(note))
        if proof_document_id is not None and (
            self._proofs is None
            or not await self._proofs.known(tenant_id, appointment, proof_document_id)
        ):
            raise ValidationError("that document is not one of the order's")
        cleaned = clean_note(note)
        person = Booker(origin="person", user_id=user_id)
        if appointment.status in ("booked", "confirmed", "en_route"):
            await self._scheduling.move(tenant_id, appointment.id, "done", person)
        if appointment.order_id is not None and self._deliveries is not None:
            await self._deliveries.delivered(
                tenant_id, appointment.order_id, proof_document_id=proof_document_id, by=user_id
            )
        now = self._now()
        kept = replace(
            stop,
            status="delivered",
            arrived_at=stop.arrived_at or now,
            finished_at=now,
            note=cleaned,
            proof_document_id=proof_document_id or stop.proof_document_id,
            updated_at=now,
            by_user=user_id,
        )
        await self._store.save_stop(kept)
        return await self._stop_view(kept)

    async def not_delivered(
        self, tenant_id: UUID, user_id: UUID, stop_id: UUID, *, reason_code: str, note: str = ""
    ) -> StopView:
        """The stop was not delivered: the appointment is a no-show with the reason, and a
        person is asked to book again."""
        route, stop, appointment = await self._my_stop(tenant_id, user_id, stop_id)
        route = await self._started(tenant_id, route)
        if stop.status in ENDED_STOP:
            raise ConflictError("that stop is already finished")
        words = reason_of(reason_code)
        cleaned = clean_note(note)
        if appointment is None:
            return await self._not_carried(route, stop, user_id, reason_code, words, cleaned)
        said = f"Not delivered: {words}" + (f". {cleaned}" if cleaned else "")
        if appointment.status in ("booked", "confirmed", "en_route"):
            await self._scheduling.move(
                tenant_id,
                appointment.id,
                "no_show",
                Booker(origin="person", user_id=user_id),
                said[:500],
            )
        if self._deliveries is not None:
            await self._deliveries.not_delivered(tenant_id, appointment, said[:500], by=user_id)
        now = self._now()
        kept = replace(
            stop,
            status="not_delivered",
            arrived_at=stop.arrived_at or now,
            finished_at=now,
            reason_code=reason_code,
            note=cleaned,
            updated_at=now,
            by_user=user_id,
        )
        await self._store.save_stop(kept)
        return await self._stop_view(kept)

    async def photo(
        self, tenant_id: UUID, user_id: UUID, stop_id: UUID, data: bytes, content_type: str
    ) -> StopView:
        """A photo taken at the stop, kept as a document of its order (or record)."""
        _route, stop, appointment = await self._my_stop(tenant_id, user_id, stop_id)
        if appointment is None:
            raise ValidationError("a photo is kept on a stop's order, and a transfer has none")
        if self._proofs is None:
            raise ServiceUnavailableError("documents are not connected")
        kind = content_type.split(";")[0].strip().lower()
        if kind not in PHOTO_TYPES:
            raise ValidationError("send the photo as a JPEG, PNG, WebP or HEIC picture")
        if not data or len(data) > MAX_PHOTO:
            raise ValidationError("a photo is at most 8 MB")
        document_id = await self._proofs.keep_photo(tenant_id, appointment, data, kind, by=user_id)
        kept = replace(stop, photo_document_id=document_id, updated_at=self._now())
        await self._store.save_stop(kept)
        return await self._stop_view(kept)

    # ---- transfers carried on a route -----------------------------------------------------

    async def _carried(self, route: Route, stop: Stop, user_id: UUID, note: str) -> StopView:
        """A transfer picked up (shipped from its source) or dropped off (received in full
        at its destination), through inventory's own service."""
        transfers = self._need_transfers()
        assert stop.transfer_id is not None
        found = await transfers.transfer(route.tenant_id, stop.transfer_id)
        if found is None:
            raise NotFoundError("transfer not found")
        if stop.leg == "pickup":
            if found.status == "requested":
                resource = await self._scheduling.resource(route.tenant_id, route.resource_id)
                await transfers.ship(
                    route.tenant_id,
                    found.id,
                    by=user_id,
                    carried_by=f"Route of {resource.name} on {route.day.isoformat()}",
                )
            elif found.status != "shipped":
                raise ConflictError(f"transfer {found.number} is {found.status}")
        else:
            if found.status == "requested":
                raise ConflictError("pick the transfer up before dropping it off")
            if found.status == "shipped":
                await transfers.receive(route.tenant_id, found.id, by=user_id)
            elif found.status != "received":
                raise ConflictError(f"transfer {found.number} is {found.status}")
        now = self._now()
        kept = replace(
            stop,
            status="delivered",
            arrived_at=stop.arrived_at or now,
            finished_at=now,
            note=note,
            updated_at=now,
            by_user=user_id,
        )
        await self._store.save_stop(kept)
        return await self._stop_view(kept)

    async def _not_carried(
        self, route: Route, stop: Stop, user_id: UUID, code: str, words: str, note: str
    ) -> StopView:
        """A transfer not picked up (its drop on this route ends with it) or not dropped
        off (still in transit). Either way it goes back to the queue and a person is
        asked."""
        transfers = self._need_transfers()
        assert stop.transfer_id is not None
        now = self._now()
        ending = [stop]
        if stop.leg == "pickup":
            ending += [
                s
                for s in await self._store.stops(route.tenant_id, route.id)
                if s.transfer_id == stop.transfer_id and s.leg == "drop" and s.open
            ]
        for done in ending:
            await self._store.save_stop(
                replace(
                    done,
                    status="not_delivered",
                    arrived_at=done.arrived_at or (now if done.id == stop.id else None),
                    finished_at=now,
                    reason_code=code,
                    note=note,
                    updated_at=now,
                    by_user=user_id,
                )
            )
        what = "picked up" if stop.leg == "pickup" else "dropped off"
        said = f"Not {what}: {words}" + (f". {note}" if note else "")
        await transfers.not_moved(route.tenant_id, stop.transfer_id, said[:500], by=user_id)
        kept = await self._stop(route.tenant_id, stop.id)
        return await self._stop_view(kept)

    # ---- the technician's phones ----------------------------------------------------------

    async def register_device(
        self, tenant_id: UUID, user_id: UUID, token: str, platform: str
    ) -> PushDevice:
        """This person's phone takes push notices about their route."""
        if self._devices is None:
            raise ServiceUnavailableError("push notices are not configured")
        now = self._now()
        return await self._devices.register(
            PushDevice(
                id=self._new_id(),
                tenant_id=tenant_id,
                user_id=user_id,
                token=check_push_token(token),
                platform=push_platform_of(platform),
                created_at=now,
                last_seen_at=now,
            ),
            keep=MAX_DEVICES,
        )

    async def forget_device(self, tenant_id: UUID, user_id: UUID, token: str) -> bool:
        """The phone takes no more notices (signed out, or the person said no)."""
        if self._devices is None:
            return False
        return await self._devices.forget(tenant_id, token.strip(), user_id=user_id)

    # ---- where the technician is ----------------------------------------------------------

    async def report_position(
        self,
        tenant_id: UUID,
        user_id: UUID,
        *,
        latitude: float,
        longitude: float,
        accuracy_m: int | None = None,
    ) -> Position:
        """Keep the technician's last position, only while one of their routes is started
        today and only within their working hours; otherwise it is refused and nothing is
        kept."""
        check_position(latitude, longitude, accuracy_m)
        now = self._now()
        for resource in await self._mine(tenant_id, user_id):
            time_zone = await self._scheduling.zone_of(tenant_id, resource.branch_id)
            local = now.astimezone(zone(time_zone))
            routes = await self._store.routes(
                tenant_id, day=local.date(), resource_ids=[resource.id], statuses=("started",)
            )
            if not routes:
                continue
            if not await self._scheduling.working_now(resource, now):
                raise ConflictError("your location is kept only within your working hours")
            position = Position(
                tenant_id=tenant_id,
                resource_id=resource.id,
                user_id=user_id,
                route_id=routes[0].id,
                latitude=latitude,
                longitude=longitude,
                accuracy_m=accuracy_m,
                reported_at=now,
            )
            await self._store.save_position(position)
            return position
        raise ConflictError("your location is kept only while your route is started")

    async def positions(self, tenant_id: UUID) -> list[tuple[Position, Resource]]:
        """Each technician's last position, reported within the last twelve hours."""
        cutoff = self._now() - POSITION_KEPT
        out: list[tuple[Position, Resource]] = []
        for position in await self._store.positions(tenant_id):
            if position.reported_at < cutoff:
                continue
            out.append((position, await self._scheduling.resource(tenant_id, position.resource_id)))
        return out

    async def forget_positions(self, tenant_id: UUID) -> int:
        """Forget every position reported more than twelve hours ago (the job)."""
        return await self._store.forget_positions_before(tenant_id, self._now() - POSITION_KEPT)
