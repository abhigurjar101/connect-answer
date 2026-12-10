"""What the old Calendar's last fields need: a one-day change of hours with its own seats
and kept for some appointment types, time off moved to other times, the truck a person
drives, the map picture, and the reason lists. All names are invented."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

import pytest

from connect.integrations.ports import MapBox, NotConnected
from connect.integrations.routing.fake import FakePictures
from connect.modules.scheduling.application.routes import RouteService
from connect.modules.scheduling.application.service import SchedulingService
from connect.modules.scheduling.domain.appointments import Booker, BookingDraft
from connect.modules.scheduling.domain.calendar import Interval
from connect.modules.scheduling.tests.fakes import (
    FixedBranches,
    MemoryRouteStore,
    MemorySchedulingStore,
)
from connect.platform.common.errors import (
    ConflictError,
    ServiceUnavailableError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
BRANCH = UUID("44444444-4444-4444-8444-444444444444")
ORDER = UUID("66666666-6666-4666-8666-666666666666")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
MONDAY = date(2026, 11, 30)
PERSON = Booker(origin="person", user_id=USER)


def _chicago(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), UTC) + timedelta(hours=6)


def _service() -> SchedulingService:
    return SchedulingService(
        MemorySchedulingStore(), FixedBranches({BRANCH: "America/Chicago"}), now=lambda: NOW
    )


async def _setup(service: SchedulingService) -> tuple[UUID, UUID, UUID]:
    van = await service.add_resource(
        TENANT, name="Van one", kind="vehicle", branch_id=BRANCH, capacity=1
    )
    await service.set_week(
        TENANT, "branch", BRANCH, [Interval(d, time(9), time(17)) for d in range(5)]
    )
    delivery = await service.add_type(
        TENANT,
        code="DEL",
        name="Delivery",
        minutes=60,
        mode="delivery",
        resource_kinds=("vehicle",),
    )
    pickup = await service.add_type(
        TENANT,
        code="PU",
        name="Pickup",
        minutes=60,
        mode="delivery",
        resource_kinds=("vehicle",),
    )
    return van.id, delivery.id, pickup.id


def _draft(resource_id: UUID, type_id: UUID, start: datetime) -> BookingDraft:
    return BookingDraft(
        record_type="order",
        record_id=ORDER,
        order_id=ORDER,
        type_id=type_id,
        starts_at=start,
        resource_id=resource_id,
        address="1 Fixture Lane",
        notify=False,
    )


async def test_a_day_of_extra_hours_takes_its_own_seats_and_only_its_types() -> None:
    service = _service()
    van, delivery, pickup = await _setup(service)
    change, _ = await service.add_hour_exception(
        TENANT,
        USER,
        "resource",
        van,
        day=MONDAY,
        stretches=[(time(9), time(11))],
        reason="Extra hours",
        capacity=2,
        type_ids=[delivery],
    )
    assert change.capacity == 2 and change.type_ids == (delivery,)
    slots, _ = await service.slots(TENANT, type_id=delivery, first_day=MONDAY, last_day=MONDAY)
    assert [s.seats_left for s in slots] == [2, 2]
    none, total = await service.slots(TENANT, type_id=pickup, first_day=MONDAY, last_day=MONDAY)
    assert total == 0 and not none
    first = await service.book(TENANT, _draft(van, delivery, _chicago(MONDAY, 9)), PERSON)
    second = await service.book(TENANT, _draft(van, delivery, _chicago(MONDAY, 9)), PERSON)
    assert (first.seat, second.seat) == (1, 2)
    with pytest.raises(ConflictError):
        await service.book(TENANT, _draft(van, delivery, _chicago(MONDAY, 9)), PERSON)
    with pytest.raises(ValidationError, match="kept for other"):
        await service.book(TENANT, _draft(van, pickup, _chicago(MONDAY, 10)), PERSON)
    # Another day is the plain week: one seat, any type.
    tuesday, _ = await service.slots(
        TENANT,
        type_id=pickup,
        first_day=MONDAY + timedelta(days=1),
        last_day=MONDAY + timedelta(days=1),
    )
    assert tuesday and tuesday[0].seats_left == 1


async def test_hours_kept_for_an_unknown_type_or_too_many_seats_are_refused() -> None:
    service = _service()
    van, _delivery, _pickup = await _setup(service)
    with pytest.raises(ValidationError):
        await service.add_hour_exception(
            TENANT, USER, "resource", van, day=MONDAY, stretches=[], capacity=101
        )
    with pytest.raises(Exception, match="not found"):
        await service.add_hour_exception(
            TENANT, USER, "resource", van, day=MONDAY, stretches=[], type_ids=[USER]
        )


async def test_time_off_moves_to_other_times_and_the_old_one_is_kept() -> None:
    service = _service()
    van, _delivery, _pickup = await _setup(service)
    block = await service.add_block(
        TENANT,
        USER,
        kind="time_off",
        starts_at=_chicago(MONDAY, 12),
        ends_at=_chicago(MONDAY, 13),
        reason="Break",
        resource_id=van,
    )
    moved = await service.change_block(
        TENANT,
        USER,
        block.id,
        starts_at=_chicago(MONDAY, 14),
        ends_at=_chicago(MONDAY, 15),
        reason="Break: lunch",
    )
    assert moved.id != block.id and moved.resource_id == van and moved.reason == "Break: lunch"
    found = await service.blocks(TENANT, _chicago(MONDAY, 0), _chicago(MONDAY, 23))
    assert [b.id for b in found] == [moved.id]
    with pytest.raises(ConflictError):
        await service.change_block(
            TENANT, USER, block.id, starts_at=moved.starts_at, ends_at=moved.ends_at, reason=""
        )
    holiday = await service.add_block(
        TENANT,
        USER,
        kind="holiday",
        starts_at=_chicago(MONDAY, 0),
        ends_at=_chicago(MONDAY, 23),
        reason="Closed",
    )
    with pytest.raises(ValidationError):
        await service.change_block(
            TENANT,
            USER,
            holiday.id,
            starts_at=holiday.starts_at,
            ends_at=holiday.ends_at,
            reason="",
        )


async def test_a_person_drives_a_vehicle_resource() -> None:
    service = _service()
    van, _delivery, _pickup = await _setup(service)
    room = await service.add_resource(TENANT, name="Fitting room", kind="room", branch_id=BRANCH)
    tech = await service.add_resource(
        TENANT, name="Tech Able", kind="person", branch_id=BRANCH, vehicle_id=van
    )
    assert tech.vehicle_id == van
    with pytest.raises(ValidationError, match="vehicle"):
        await service.change_resource(
            TENANT, tech.id, name="Tech Able", branch_id=BRANCH, capacity=1, vehicle_id=room.id
        )
    cleared = await service.change_resource(
        TENANT, tech.id, name="Tech Able", branch_id=BRANCH, capacity=1
    )
    assert cleared.vehicle_id is None
    # A vehicle drives no other vehicle.
    other = await service.add_resource(
        TENANT, name="Van two", kind="vehicle", branch_id=BRANCH, vehicle_id=van
    )
    assert other.vehicle_id is None


class _Unset:
    def picture(self, box: MapBox, *, width: int, height: int) -> tuple[bytes, str]:
        raise NotConnected("no key")


def test_the_map_picture_sends_only_the_box_and_says_not_set_up() -> None:
    service = _service()
    box = MapBox(west=-95.3, south=38.7, east=-94.7, north=39.3)
    plain = RouteService(MemoryRouteStore(), service, pictures=FakePictures())
    data, kind = plain.map_picture(box, width=400, height=200)
    assert kind == "image/svg+xml" and data.startswith(b"<svg")
    with pytest.raises(ValidationError):
        plain.map_picture(MapBox(west=1, south=2, east=0, north=3), width=400, height=200)
    unset = RouteService(MemoryRouteStore(), service, pictures=_Unset())
    with pytest.raises(ServiceUnavailableError, match="not set up"):
        unset.map_picture(box, width=400, height=200)
    none = RouteService(MemoryRouteStore(), service)
    with pytest.raises(ServiceUnavailableError):
        none.map_picture(box, width=400, height=200)
