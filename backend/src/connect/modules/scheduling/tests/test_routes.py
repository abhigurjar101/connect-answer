"""Routes, repeating hours, yearly holidays, the calendar, capacity, suggestions and the
order following its appointment, with the records in memory and the local map fakes. All
names and addresses are invented.

Parity list (from the existing product's routing and calendar notes, as tests):

- Deliveries waiting for a day and a technician are listed; one on a route is not.
- A person orders a route; moving a stop up or down is the keyboard's way; a stop already
  reached stays before the ones still waiting.
- The optimiser's order is a proposal: nothing changes until a person takes it.
- A technician sees only their own route, marks a stop arrived, delivered (the order is
  delivered with the signed ticket as proof) or not delivered with a reason.
- Working hours repeat every week or every few weeks; a series is split from a day, and
  the appointments it leaves outside the hours are listed, still booked.
- A yearly holiday comes back next year; removing it for every year keeps past years.
- Who could take an appointment is suggested, best first; nothing is booked by it.
- A booking event moves the order only as the client chose; never to cancelled.
- The technician's position is kept only on a started route and within working hours,
  only the last one, and is forgotten after twelve hours or when the route is finished.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

import pytest

from connect.integrations.ports import FeedRoute, FeedStop
from connect.integrations.routing.fake import FakeGeocoder, FakeRouteFeed, FakeRouting
from connect.modules.scheduling.application.ports import TransferFacts, TransferPlace
from connect.modules.scheduling.application.routes import RouteService, StopView
from connect.modules.scheduling.application.service import SchedulingService
from connect.modules.scheduling.domain.appointments import Appointment, Booker, BookingDraft
from connect.modules.scheduling.domain.calendar import (
    HoursRule,
    Interval,
    Settings,
    WorkingTime,
    check_settings,
)
from connect.modules.scheduling.domain.routes import (
    Stop,
    best_order,
    check_order,
    moved,
    pairs_kept,
    path_minutes,
    route_notice,
    score,
    zip_of,
)
from connect.modules.scheduling.tests.fakes import (
    FixedAreas,
    FixedBranches,
    FixedDepots,
    FixedDetails,
    HeardNotices,
    KeptDeliveries,
    KeptPhotos,
    MemoryPushDevices,
    MemoryRouteStore,
    MemorySchedulingStore,
    MemoryTransfers,
    MovedOrders,
)
from connect.platform.common.errors import (
    ConflictError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
TECH = UUID("77777777-7777-4777-8777-777777777777")
OTHER_TECH = UUID("88888888-8888-4888-8888-888888888888")
BRANCH = UUID("44444444-4444-4444-8444-444444444444")
CONTACT = UUID("55555555-5555-4555-8555-555555555555")
ORDER = UUID("66666666-6666-4666-8666-666666666666")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)  # Thursday, 09:00 in Chicago
TODAY = date(2026, 11, 26)
MONDAY = date(2026, 11, 30)
PERSON = Booker(origin="person", user_id=USER)


def _appt(view: StopView) -> Appointment:
    assert view.appointment is not None
    return view.appointment


def _chicago(day: date, hour: int, minute: int = 0) -> datetime:
    """Chicago is UTC-6 in November."""
    return datetime.combine(day, time(hour, minute), UTC) + timedelta(hours=6)


class Rig:
    def __init__(self, *, maps: bool = True) -> None:
        self.store = MemorySchedulingStore()
        self.route_store = MemoryRouteStore()
        self.orders = MovedOrders()
        self.deliveries = KeptDeliveries()
        self.photos = KeptPhotos()
        self.details = FixedDetails()
        self.feed = FakeRouteFeed()
        self.transfers = MemoryTransfers()
        self.notices = HeardNotices()
        self.devices = MemoryPushDevices()
        self.areas = FixedAreas()
        self.clock = NOW
        self.service = SchedulingService(
            self.store,
            FixedBranches({BRANCH: "America/Chicago"}),
            order_events=self.orders,
            now=lambda: self.clock,
        )
        self.routes = RouteService(
            self.route_store,
            self.service,
            depots=FixedDepots(),
            details=self.details,
            deliveries=self.deliveries,
            proofs=self.photos,
            geocoder=FakeGeocoder() if maps else None,
            routing=FakeRouting() if maps else None,
            feed=self.feed,
            transfers=self.transfers,
            notices=self.notices,
            devices=self.devices,
            areas=self.areas,
            now=lambda: self.clock,
        )

    async def setup(self) -> tuple[UUID, UUID, UUID]:
        tech = await self.service.add_resource(
            TENANT, name="Tech Able", kind="person", branch_id=BRANCH, user_id=TECH
        )
        other = await self.service.add_resource(
            TENANT, name="Tech Baker", kind="person", branch_id=BRANCH, user_id=OTHER_TECH
        )
        week = [Interval(d, time(9), time(17)) for d in range(5)]
        await self.service.set_week(TENANT, "branch", BRANCH, week)
        kind = await self.service.add_type(
            TENANT,
            code="DEL",
            name="Delivery",
            minutes=30,
            mode="delivery",
            resource_kinds=("person",),
        )
        return tech.id, other.id, kind.id

    async def book(
        self,
        resource_id: UUID | None,
        type_id: UUID,
        start: datetime,
        address: str,
        *,
        order_id: UUID | None = ORDER,
    ) -> Appointment:
        return await self.service.book(
            TENANT,
            BookingDraft(
                record_type="order",
                record_id=order_id or ORDER,
                order_id=order_id,
                contact_id=CONTACT,
                type_id=type_id,
                starts_at=start,
                resource_id=resource_id,
                branch_id=BRANCH,
                address=address,
                notify=False,
            ),
            PERSON,
        )


# ---- the domain --------------------------------------------------------------------------


def test_best_order_never_drives_further_than_the_order_given() -> None:
    minutes = [
        [0, 10, 2, 9],
        [10, 0, 8, 1],
        [2, 8, 0, 7],
        [9, 1, 7, 0],
    ]
    best = best_order(minutes)
    assert sorted(best) == [1, 2, 3]
    assert path_minutes(minutes, best) <= path_minutes(minutes, [1, 2, 3])
    assert best == [2, 3, 1]
    assert best_order(minutes, fixed=1)[0] == 1


def test_moving_a_stop_at_an_end_leaves_it_there() -> None:
    a, b, c = UUID(int=1), UUID(int=2), UUID(int=3)
    assert moved([a, b, c], c, "up") == [a, c, b]
    assert moved([a, b, c], a, "up") == [a, b, c]
    assert moved([a, b, c], c, "down") == [a, b, c]
    with pytest.raises(ValidationError):
        moved([a, b], c, "up")


def test_a_stop_already_reached_stays_before_the_waiting_ones() -> None:
    def stop(n: int, status: str) -> Stop:
        return Stop(
            id=UUID(int=n),
            tenant_id=TENANT,
            route_id=UUID(int=9),
            appointment_id=UUID(int=100 + n),
            position=n,
            status=status,  # type: ignore[arg-type]
            created_at=NOW,
            updated_at=NOW,
        )

    stops = [stop(1, "delivered"), stop(2, "waiting"), stop(3, "waiting")]
    assert [s.id for s in check_order(stops, [UUID(int=1), UUID(int=3), UUID(int=2)])] == [
        UUID(int=1),
        UUID(int=3),
        UUID(int=2),
    ]
    with pytest.raises(ConflictError):
        check_order(stops, [UUID(int=2), UUID(int=1), UUID(int=3)])
    with pytest.raises(ValidationError):
        check_order(stops, [UUID(int=1), UUID(int=2)])


def test_a_score_names_its_reasons() -> None:
    value, reasons = score(
        same_branch=True, booked_minutes=60, working_minutes=480, distance_km=8.0
    )
    assert 0 < value <= 100 and len(reasons) == 3
    lighter, _ = score(same_branch=True, booked_minutes=0, working_minutes=480, distance_km=8.0)
    assert lighter > value


def test_an_appointment_never_cancels_an_order_by_itself() -> None:
    with pytest.raises(ValidationError):
        check_settings(Settings(tenant_id=TENANT, order_moves={"no_show": "cancelled"}))
    with pytest.raises(ValidationError):
        check_settings(Settings(tenant_id=TENANT, order_moves={"lunch": "open"}))
    check_settings(Settings(tenant_id=TENANT, order_moves={"booked": "on_hold"}))


def test_a_series_every_second_week_and_a_one_day_change() -> None:
    rule = HoursRule(
        id=UUID(int=1),
        tenant_id=TENANT,
        owner="resource",
        owner_id=UUID(int=2),
        starts_on=MONDAY,
        intervals=(Interval(0, time(8), time(12)),),
        created_at=NOW,
        every_weeks=2,
    )
    hours = WorkingTime(week=(Interval(0, time(9), time(17)),), rules=(rule,), exceptions=())
    assert hours.stretches(MONDAY) == ((time(8), time(12)),)
    assert hours.stretches(MONDAY + timedelta(days=7)) == ((time(9), time(17)),)
    assert hours.stretches(MONDAY + timedelta(days=14)) == ((time(8), time(12)),)


# ---- hours, holidays, calendar and capacity ----------------------------------------------


async def test_splitting_a_series_lists_the_bookings_it_leaves_outside() -> None:
    rig = Rig()
    tech, _other, kind = await rig.setup()
    late = await rig.book(tech, kind, _chicago(MONDAY + timedelta(days=7), 15), "2 Elm Way")
    rule, clashes = await rig.service.add_hour_rule(
        TENANT,
        USER,
        "resource",
        tech,
        starts_on=MONDAY,
        intervals=[Interval(d, time(9), time(17)) for d in range(5)],
    )
    assert clashes == []
    preview = await rig.service.preview_split(
        TENANT,
        rule.id,
        from_day=MONDAY + timedelta(days=7),
        intervals=[Interval(d, time(9), time(13)) for d in range(5)],
    )
    assert [a.id for a in preview] == [late.id]
    assert len(await rig.service.hour_rules(TENANT, "resource", tech)) == 1
    ended, new, after = await rig.service.split_rule(
        TENANT,
        USER,
        rule.id,
        from_day=MONDAY + timedelta(days=7),
        intervals=[Interval(d, time(9), time(13)) for d in range(5)],
    )
    assert ended.ends_on == MONDAY + timedelta(days=6) and new.split_from == rule.id
    assert [a.id for a in after] == [late.id]
    kept = await rig.service.appointment(TENANT, late.id)
    assert kept.status == "booked"
    # A person gives it to someone else; the history says to whom.
    moved_to = await rig.service.reassign(TENANT, late.id, _other, PERSON, "Hours changed")
    assert moved_to.resource_id == _other
    lines = await rig.service.history(TENANT, late.id)
    assert "Tech Baker" in lines[-1].reason


async def test_a_day_off_refuses_bookings_and_is_removed_again() -> None:
    rig = Rig()
    tech, _other, kind = await rig.setup()
    change, _ = await rig.service.add_hour_exception(
        TENANT, USER, "resource", tech, day=MONDAY, stretches=[], reason="Training"
    )
    with pytest.raises(ValidationError):
        await rig.book(tech, kind, _chicago(MONDAY, 10), "3 Oak Court")
    await rig.service.remove_hour_exception(TENANT, change.id)
    booked = await rig.book(tech, kind, _chicago(MONDAY, 10), "3 Oak Court")
    assert booked.status == "booked"


async def test_a_yearly_holiday_comes_back_and_stops_for_every_year() -> None:
    rig = Rig()
    await rig.setup()
    start = _chicago(date(2026, 12, 25), 0)
    block = await rig.service.add_block(
        TENANT,
        USER,
        kind="holiday",
        starts_at=start,
        ends_at=start + timedelta(days=1),
        reason="Winter holiday",
        branch_id=BRANCH,
        yearly=True,
    )
    # Next year's date is added once it is less than a year ahead, once.
    assert len(await rig.store.yearly(TENANT)) == 1
    rig.clock = NOW + timedelta(days=60)
    assert await rig.service.roll_yearly(TENANT) == 1
    assert await rig.service.roll_yearly(TENANT) == 0
    series = await rig.store.yearly(TENANT)
    assert series[1].starts_at.astimezone(UTC).date() == date(2027, 12, 25)
    removed = await rig.service.remove_block(TENANT, USER, series[1].id, every_year=True)
    assert not removed.active and not removed.yearly
    after = await rig.store.yearly(TENANT)
    first = next(b for b in after if b.id == block.id)
    assert first.active
    assert all(not b.active for b in after if b.starts_at >= series[1].starts_at)
    rig.clock = NOW + timedelta(days=800)
    assert await rig.service.roll_yearly(TENANT) == 0


async def test_the_calendar_counts_and_capacity_show_a_day() -> None:
    rig = Rig()
    tech, _other, kind = await rig.setup()
    await rig.book(tech, kind, _chicago(MONDAY, 9), "4 Pine Street")
    await rig.book(tech, kind, _chicago(MONDAY, 10), "5 Pine Street")
    time_zone, counts = await rig.service.calendar(
        TENANT, first_day=MONDAY, last_day=MONDAY + timedelta(days=6), branch_id=BRANCH
    )
    assert time_zone == "America/Chicago" and counts == [(MONDAY, "booked", 2)]
    with pytest.raises(ValidationError):
        await rig.service.calendar(TENANT, first_day=MONDAY, last_day=MONDAY + timedelta(days=90))
    loads = {r.id: load for r, load in await rig.service.capacity(TENANT, MONDAY)}
    assert loads[tech].working_minutes == 480 and loads[tech].held_minutes == 60
    assert loads[tech].appointments == 2 and loads[tech].free_minutes == 420


async def test_a_booking_moves_its_order_only_as_the_client_chose() -> None:
    rig = Rig()
    tech, _other, kind = await rig.setup()
    await rig.book(tech, kind, _chicago(MONDAY, 9), "6 Birch Road")
    assert rig.orders.events == []
    await rig.service.save_settings(
        Settings(tenant_id=TENANT, order_moves={"booked": "on_hold", "done": "open"}), USER
    )
    second = await rig.book(tech, kind, _chicago(MONDAY, 11), "7 Birch Road")
    assert rig.orders.events == [(second.id, "booked", "on_hold")]
    await rig.service.move(TENANT, second.id, "confirmed", PERSON)
    assert len(rig.orders.events) == 1


# ---- suggestions -------------------------------------------------------------------------


async def test_suggestions_rank_free_people_and_book_nothing() -> None:
    rig = Rig()
    tech, other, kind = await rig.setup()
    request = await rig.book(None, kind, _chicago(MONDAY, 13), "8 Cedar Lane")
    await rig.book(tech, kind, _chicago(MONDAY, 9), "9 Cedar Lane")
    found = await rig.routes.suggest(TENANT, request.id)
    assert [s.resource_id for s in found] == [other, tech]
    assert found[0].reasons and found[0].distance_km is not None
    assert (await rig.service.appointment(TENANT, request.id)).resource_id is None


# ---- planning routes ---------------------------------------------------------------------


async def test_a_route_is_planned_ordered_and_proposed() -> None:
    rig = Rig()
    tech, other, kind = await rig.setup()
    first = await rig.book(None, kind, _chicago(MONDAY, 9), "10 North Road")
    second = await rig.book(other, kind, _chicago(MONDAY, 10), "11 South Road")
    third = await rig.book(tech, kind, _chicago(MONDAY, 11), "12 East Road")
    queue = await rig.routes.queue(TENANT, MONDAY, branch_id=BRANCH)
    assert [a.id for a in queue] == [first.id, second.id, third.id]
    route = await rig.routes.plan(TENANT, USER, MONDAY, tech)
    with pytest.raises(ConflictError):
        await rig.routes.plan(TENANT, USER, MONDAY, tech)
    view = await rig.routes.add_stops(TENANT, USER, route.id, [first.id, second.id, third.id])
    assert [_appt(v).id for v in view.stops] == [first.id, second.id, third.id]
    assert all(_appt(v).resource_id == tech for v in view.stops)
    assert await rig.routes.queue(TENANT, MONDAY) == []
    today = await rig.routes.today(TENANT, MONDAY)
    assert all(stop is not None for _a, stop in today)

    view = await rig.routes.move_stop(TENANT, USER, view.stops[2].stop.id, "up")
    assert [_appt(v).id for v in view.stops] == [first.id, third.id, second.id]
    assert [v.stop.position for v in view.stops] == [1, 2, 3]

    timed = await rig.routes.times(TENANT, USER, route.id)
    assert timed.drive_minutes is not None
    assert all(v.stop.arrive_by is not None for v in timed.stops)

    proposal = await rig.routes.proposal(TENANT, route.id)
    assert sorted(proposal.stop_ids) == sorted(v.stop.id for v in view.stops)
    assert proposal.minutes_proposed <= proposal.minutes_now
    unchanged = await rig.routes.route(TENANT, route.id)
    assert [v.stop.id for v in unchanged.stops] == [v.stop.id for v in view.stops]
    taken = await rig.routes.take_proposal(TENANT, USER, route.id, proposal.stop_ids)
    assert [v.stop.id for v in taken.stops] == list(proposal.stop_ids)
    assert taken.route.optimized_at is not None

    removed = await rig.routes.remove_stop(TENANT, USER, taken.stops[0].stop.id)
    assert len(removed.stops) == 2
    assert [a.id for a in await rig.routes.queue(TENANT, MONDAY)] == [_appt(taken.stops[0]).id]
    with pytest.raises(ConflictError):
        await rig.routes.cancel(TENANT, USER, route.id)


async def test_without_a_map_ordering_works_and_drive_times_say_not_connected() -> None:
    rig = Rig(maps=False)
    tech, _other, kind = await rig.setup()
    first = await rig.book(tech, kind, _chicago(MONDAY, 9), "13 West Road")
    route = await rig.routes.plan(TENANT, USER, MONDAY, tech)
    await rig.routes.add_stops(TENANT, USER, route.id, [first.id])
    with pytest.raises(ServiceUnavailableError):
        await rig.routes.times(TENANT, USER, route.id)
    with pytest.raises(ServiceUnavailableError):
        await rig.routes.proposal(TENANT, route.id)


async def test_an_appointment_of_another_day_stays_off_the_route() -> None:
    rig = Rig()
    tech, _other, kind = await rig.setup()
    later = await rig.book(tech, kind, _chicago(MONDAY + timedelta(days=1), 9), "14 Gate Road")
    route = await rig.routes.plan(TENANT, USER, MONDAY, tech)
    with pytest.raises(ValidationError):
        await rig.routes.add_stops(TENANT, USER, route.id, [later.id])


async def test_the_route_feed_fills_a_route_and_names_what_did_not_match() -> None:
    rig = Rig()
    tech, _other, kind = await rig.setup()
    await rig.service.change_resource(
        TENANT, tech, name="Tech Able", branch_id=BRANCH, capacity=1, user_id=TECH, feed_ref="D-7"
    )
    booked = await rig.book(tech, kind, _chicago(MONDAY, 9), "15 Feed Street")
    rig.details.numbers["SO-1"] = ORDER
    rig.feed.add_route(
        FeedRoute(
            route_ref="R-1",
            driver_ref="D-7",
            day=MONDAY,
            stops=(FeedStop(1, "SO-1"), FeedStop(2, "SO-404")),
        )
    )
    rig.feed.add_route(FeedRoute(route_ref="R-2", driver_ref="D-9", day=MONDAY, stops=()))
    lines = await rig.routes.import_feed(TENANT, USER, MONDAY)
    assert [(line.order_reference, line.done) for line in lines] == [
        ("SO-1", True),
        ("SO-404", False),
        ("", False),
    ]
    routes = await rig.routes.routes(TENANT, MONDAY)
    assert routes[0].route.source == "feed"
    assert [_appt(v).id for v in routes[0].stops] == [booked.id]


# ---- the technician's day ----------------------------------------------------------------


async def test_a_technician_works_only_their_own_route() -> None:
    rig = Rig()
    tech, _other, kind = await rig.setup()
    first = await rig.book(tech, kind, _chicago(MONDAY, 9), "16 Field Road")
    second = await rig.book(tech, kind, _chicago(MONDAY, 10), "17 Field Road")
    route = await rig.routes.plan(TENANT, USER, MONDAY, tech)
    view = await rig.routes.add_stops(TENANT, USER, route.id, [first.id, second.id])
    assert await rig.routes.my_routes(TENANT, OTHER_TECH, MONDAY) == []
    with pytest.raises(PermissionDeniedError):
        await rig.routes.arrived(TENANT, OTHER_TECH, view.stops[0].stop.id)

    mine = await rig.routes.my_routes(TENANT, TECH, MONDAY)
    assert [r.route.id for r in mine] == [route.id]
    arrived = await rig.routes.arrived(TENANT, TECH, view.stops[0].stop.id)
    assert arrived.stop.status == "arrived" and _appt(arrived).status == "en_route"
    assert (await rig.routes.route(TENANT, route.id)).route.status == "started"

    with pytest.raises(ValidationError):
        await rig.routes.delivered(TENANT, TECH, arrived.stop.id, proof_document_id=UUID(int=5))
    photo = await rig.routes.photo(TENANT, TECH, arrived.stop.id, b"\xff\xd8 made up", "image/jpeg")
    assert photo.stop.photo_document_id is not None
    with pytest.raises(ValidationError):
        await rig.routes.photo(TENANT, TECH, arrived.stop.id, b"text", "text/plain")
    done = await rig.routes.delivered(
        TENANT, TECH, arrived.stop.id, proof_document_id=photo.stop.photo_document_id
    )
    assert done.stop.status == "delivered" and _appt(done).status == "done"
    assert rig.deliveries.delivered_orders == [(ORDER, photo.stop.photo_document_id)]

    with pytest.raises(ValidationError):
        await rig.routes.not_delivered(TENANT, TECH, view.stops[1].stop.id, reason_code="lunch")
    missed = await rig.routes.not_delivered(
        TENANT, TECH, view.stops[1].stop.id, reason_code="not_home", note="Left a card"
    )
    assert missed.stop.status == "not_delivered" and _appt(missed).status == "no_show"
    assert rig.deliveries.missed and "No one was home" in rig.deliveries.missed[0][1]
    with pytest.raises(ConflictError):
        await rig.routes.delivered(TENANT, TECH, view.stops[1].stop.id)

    finished = await rig.routes.finish(TENANT, TECH, route.id)
    assert finished.route.status == "finished"


async def test_a_position_is_kept_only_on_a_started_route_in_working_hours() -> None:
    rig = Rig()
    tech, _other, kind = await rig.setup()
    booked = await rig.book(tech, kind, _chicago(TODAY, 10), "18 Today Road")
    with pytest.raises(ConflictError):
        await rig.routes.report_position(TENANT, TECH, latitude=39.0, longitude=-95.0)
    route = await rig.routes.plan(TENANT, USER, TODAY, tech)
    await rig.routes.add_stops(TENANT, USER, route.id, [booked.id])
    with pytest.raises(ConflictError):
        await rig.routes.report_position(TENANT, TECH, latitude=39.0, longitude=-95.0)
    await rig.routes.start(TENANT, TECH, route.id)
    kept = await rig.routes.report_position(
        TENANT, TECH, latitude=39.01, longitude=-95.02, accuracy_m=12
    )
    assert kept.resource_id == tech
    again = await rig.routes.report_position(TENANT, TECH, latitude=39.02, longitude=-95.03)
    found = await rig.routes.positions(TENANT)
    assert len(found) == 1 and found[0][0].latitude == again.latitude
    with pytest.raises(ValidationError):
        await rig.routes.report_position(TENANT, TECH, latitude=95.0, longitude=0.0)

    rig.clock = _chicago(TODAY, 18)
    with pytest.raises(ConflictError):
        await rig.routes.report_position(TENANT, TECH, latitude=39.0, longitude=-95.0)

    rig.clock = NOW + timedelta(hours=13)
    assert await rig.routes.positions(TENANT) == []
    assert await rig.routes.forget_positions(TENANT) == 1
    assert rig.route_store.kept == {}


async def test_finishing_the_route_forgets_the_position() -> None:
    rig = Rig()
    tech, _other, kind = await rig.setup()
    booked = await rig.book(tech, kind, _chicago(TODAY, 10), "19 Today Road")
    route = await rig.routes.plan(TENANT, USER, TODAY, tech)
    await rig.routes.add_stops(TENANT, USER, route.id, [booked.id])
    await rig.routes.start(TENANT, TECH, route.id)
    await rig.routes.report_position(TENANT, TECH, latitude=39.0, longitude=-95.0)
    await rig.routes.finish(TENANT, TECH, route.id)
    assert rig.route_store.kept == {}


# ---- transfers carried on a technician's route -------------------------------------------

WAREHOUSE = TransferPlace(UUID(int=501), "Main warehouse", "1 Store Road, Testville 75001", BRANCH)
SHELF = TransferPlace(UUID(int=502), "North shelf", "2 Shelf Lane, Testville 75002", None)


def _transfer(n: int, status: str = "requested") -> TransferFacts:
    return TransferFacts(
        id=UUID(int=600 + n),
        number=f"TR-{n:06d}",
        status=status,
        source=WAREHOUSE,
        destination=SHELF,
        units=3,
        lines=1,
        requested_at=NOW - timedelta(days=n),
    )


def test_a_drop_stays_after_its_pickup() -> None:
    def stop(n: int, leg: str | None, transfer: int | None) -> Stop:
        return Stop(
            id=UUID(int=n),
            tenant_id=TENANT,
            route_id=UUID(int=9),
            appointment_id=None if transfer else UUID(int=100 + n),
            transfer_id=UUID(int=transfer) if transfer else None,
            leg=leg,  # type: ignore[arg-type]
            position=n,
            status="waiting",
            created_at=NOW,
            updated_at=NOW,
        )

    pickup, drop, other = stop(1, "pickup", 7), stop(2, "drop", 7), stop(3, None, None)
    stops = [pickup, drop, other]
    check_order(stops, [pickup.id, other.id, drop.id])
    with pytest.raises(ConflictError):
        check_order(stops, [drop.id, pickup.id, other.id])
    assert pairs_kept([drop.id, other.id, pickup.id], stops) == [other.id, pickup.id, drop.id]
    assert zip_of("1 Store Road, Testville, TX 75001-1234") == "75001"
    assert zip_of("No number here") == ""


async def test_a_transfer_is_picked_up_and_dropped_off_on_a_route() -> None:
    rig = Rig()
    tech, _other, kind = await rig.setup()
    asked = rig.transfers.add(_transfer(1))
    in_transit = rig.transfers.add(_transfer(2, "shipped"))
    rig.transfers.add(_transfer(3, "received"))
    booked = await rig.book(tech, kind, _chicago(TODAY, 10), "20 Today Road")
    queued = await rig.routes.transfer_queue(TENANT)
    assert [t.id for t in queued] == [in_transit.id, asked.id]
    assert await rig.routes.transfer_queue(TENANT, branch_id=UUID(int=77)) == []

    route = await rig.routes.plan(TENANT, USER, TODAY, tech)
    await rig.routes.add_stops(TENANT, USER, route.id, [booked.id])
    view = await rig.routes.add_transfers(TENANT, USER, route.id, [asked.id, in_transit.id])
    legs = [(v.stop.transfer_id, v.stop.leg) for v in view.stops[1:]]
    assert legs == [(asked.id, "pickup"), (asked.id, "drop"), (in_transit.id, "drop")]
    assert view.stops[1].address == WAREHOUSE.address
    assert view.stops[2].address == SHELF.address
    assert await rig.routes.transfer_queue(TENANT) == []
    with pytest.raises(ConflictError):
        await rig.routes.add_transfers(TENANT, USER, route.id, [asked.id])
    with pytest.raises(ConflictError):
        await rig.routes.add_transfers(TENANT, USER, route.id, [UUID(int=603)])

    # The drop never goes before its pickup, by hand or by the optimiser.
    pickup, drop = view.stops[1].stop, view.stops[2].stop
    with pytest.raises(ConflictError):
        await rig.routes.move_stop(TENANT, USER, drop.id, "up")
    proposal = await rig.routes.proposal(TENANT, route.id)
    order = list(proposal.stop_ids)
    assert order.index(pickup.id) < order.index(drop.id)
    timed = await rig.routes.times(TENANT, USER, route.id)
    assert all(v.stop.arrive_by is not None for v in timed.stops)

    with pytest.raises(ConflictError):
        await rig.routes.delivered(TENANT, TECH, drop.id)
    with pytest.raises(ValidationError):
        await rig.routes.photo(TENANT, TECH, pickup.id, b"\xff\xd8 made up", "image/jpeg")
    picked = await rig.routes.delivered(TENANT, TECH, pickup.id)
    assert picked.stop.status == "delivered" and rig.transfers.kept[asked.id].status == "shipped"
    assert rig.transfers.carried_by == [f"Route of Tech Able on {TODAY.isoformat()}"]
    dropped = await rig.routes.delivered(TENANT, TECH, drop.id)
    assert dropped.stop.status == "delivered"
    assert rig.transfers.kept[asked.id].status == "received"

    third = timed.stops[-1].stop if timed.stops[-1].stop.transfer_id == in_transit.id else None
    third_id = (
        third.id
        if third
        else next(v.stop.id for v in timed.stops if v.stop.transfer_id == in_transit.id)
    )
    missed = await rig.routes.not_delivered(TENANT, TECH, third_id, reason_code="no_access")
    assert missed.stop.status == "not_delivered"
    assert rig.transfers.kept[in_transit.id].status == "shipped"
    assert rig.transfers.raised and "Not dropped off" in rig.transfers.raised[0][1]
    assert [t.id for t in await rig.routes.transfer_queue(TENANT)] == [in_transit.id]


async def test_a_pickup_not_made_ends_its_drop_and_comes_off_together() -> None:
    rig = Rig()
    tech, _other, _kind = await rig.setup()
    first = rig.transfers.add(_transfer(1))
    second = rig.transfers.add(_transfer(2))
    route = await rig.routes.plan(TENANT, USER, TODAY, tech)
    view = await rig.routes.add_transfers(TENANT, USER, route.id, [first.id, second.id])
    # Taking a waiting pickup off takes its drop off too.
    after = await rig.routes.remove_stop(TENANT, USER, view.stops[2].stop.id)
    assert [v.stop.transfer_id for v in after.stops] == [first.id, first.id]
    missed = await rig.routes.not_delivered(
        TENANT, TECH, after.stops[0].stop.id, reason_code="not_loaded"
    )
    assert missed.stop.status == "not_delivered"
    again = await rig.routes.route(TENANT, route.id)
    assert [v.stop.status for v in again.stops] == ["not_delivered", "not_delivered"]
    assert rig.transfers.kept[first.id].status == "requested"
    assert {t.id for t in await rig.routes.transfer_queue(TENANT)} == {first.id, second.id}


async def test_the_technician_hears_when_their_route_changes() -> None:
    rig = Rig()
    tech, _other, kind = await rig.setup()
    first = await rig.book(tech, kind, _chicago(MONDAY, 9), "21 Notice Road")
    second = await rig.book(tech, kind, _chicago(MONDAY, 10), "22 Notice Road")
    route = await rig.routes.plan(TENANT, USER, MONDAY, tech)
    assert rig.notices.heard == []
    view = await rig.routes.add_stops(TENANT, USER, route.id, [first.id])
    assert rig.notices.heard[-1] == (route.id, TECH, 1, "assigned")
    await rig.routes.add_stops(TENANT, USER, route.id, [second.id])
    assert rig.notices.heard[-1] == (route.id, TECH, 2, "changed")
    await rig.routes.remove_stop(TENANT, USER, view.stops[0].stop.id)
    after = await rig.routes.route(TENANT, route.id)
    await rig.routes.remove_stop(TENANT, USER, after.stops[0].stop.id)
    await rig.routes.cancel(TENANT, USER, route.id)
    assert rig.notices.heard[-1] == (route.id, TECH, 0, "cancelled")
    title, body = route_notice(MONDAY, 3, "changed")
    assert (
        title == "Route changed"
        and body == "Your route for Mon 30 Nov changed. It now has 3 stops."
    )
    assert "Notice Road" not in body


async def test_a_phone_is_registered_for_push_notices_and_forgotten() -> None:
    rig = Rig()
    token = "ExponentPushToken[abcdefghij123]"
    device = await rig.routes.register_device(TENANT, TECH, token, "ios")
    assert device.platform == "ios"
    again = await rig.routes.register_device(TENANT, TECH, token, "ios")
    assert len(rig.devices.kept) == 1 and again.token == token
    with pytest.raises(ValidationError):
        await rig.routes.register_device(TENANT, TECH, "not a token", "ios")
    with pytest.raises(ValidationError):
        await rig.routes.register_device(TENANT, TECH, token, "blackberry")
    for n in range(6):
        rig.clock = NOW + timedelta(minutes=n + 1)
        await rig.routes.register_device(
            TENANT, TECH, f"ExpoPushToken[phone-number-{n}]", "android"
        )
    assert len(await rig.devices.devices(TENANT, TECH)) == 5
    assert not await rig.routes.forget_device(TENANT, OTHER_TECH, "ExpoPushToken[phone-number-5]")
    assert await rig.routes.forget_device(TENANT, TECH, "ExpoPushToken[phone-number-5]")


async def test_the_queue_suggests_where_a_delivery_goes_out_from() -> None:
    rig = Rig()
    tech, _other, kind = await rig.setup()
    near = await rig.book(tech, kind, _chicago(MONDAY, 9), "23 Zip Road, Testville, TX 75001")
    far = await rig.book(tech, kind, _chicago(MONDAY, 10), "24 Zip Road, Elsewhere, TX 79999")
    rig.areas.by_zip["75001"] = [WAREHOUSE]
    found = await rig.routes.served_from(TENANT, [near, far])
    assert found == {near.id: [WAREHOUSE]}
