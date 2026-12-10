"""Scheduling with the records in memory: free slots from working hours less holidays,
time off and held seats; the one booking path; the table of status moves with history;
rescheduling; capacity; reminders and the unconfirmed item. All names are invented.

Parity list (from the existing product's scheduling notes, as tests):

- A booking outside working hours, on a holiday or on time off is refused (old: only
  flagged, force-booked).
- Two bookings on one seat at overlapping times are refused (old: never refused).
- A resource with capacity two takes two at once, not three.
- Cancel and no-show are refused from done or cancelled; done is final.
- Booking a new time for a live appointment is a reschedule that keeps a link both ways.
- Every booking and move writes a history line with who and why.
- Slots are worked out in the branch's time zone, else the organization's.
- A reminder goes once; an unconfirmed appointment close to its time raises one item.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.scheduling.application.merges import FollowContactMerges
from connect.modules.scheduling.application.service import SchedulingService
from connect.modules.scheduling.domain.appointments import Appointment, Booker, BookingDraft, Status
from connect.modules.scheduling.domain.calendar import Interval, Settings
from connect.modules.scheduling.tests.fakes import (
    FixedBranches,
    MemorySchedulingStore,
    RaisedItems,
    SentNotices,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
BRANCH = UUID("44444444-4444-4444-8444-444444444444")
CONTACT = UUID("55555555-5555-4555-8555-555555555555")
ORDER = UUID("66666666-6666-4666-8666-666666666666")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)  # Thursday, 09:00 in Chicago
MONDAY = date(2026, 11, 30)
PERSON = Booker(origin="person", user_id=USER)


def _chicago(day: date, hour: int, minute: int = 0) -> datetime:
    """Chicago is UTC-6 in November."""
    return datetime.combine(day, time(hour, minute), UTC) + timedelta(hours=6)


class Rig:
    def __init__(self) -> None:
        self.store = MemorySchedulingStore()
        self.notices = SentNotices()
        self.items = RaisedItems()
        self.clock = NOW
        self.service = SchedulingService(
            self.store,
            FixedBranches({BRANCH: "America/Chicago"}),
            notices=self.notices,
            queue=self.items,
            self_alerting=("intake",),
            now=lambda: self.clock,
        )

    async def setup(self, capacity: int = 1) -> tuple[UUID, UUID]:
        resource = await self.service.add_resource(
            TENANT, name="Van one", kind="vehicle", branch_id=BRANCH, capacity=capacity
        )
        week = [Interval(d, time(9), time(17)) for d in range(5)]
        await self.service.set_week(TENANT, "branch", BRANCH, week)
        kind = await self.service.add_type(
            TENANT,
            code="DEL",
            name="Delivery",
            minutes=60,
            mode="delivery",
            buffer_minutes=15,
            resource_kinds=("vehicle",),
        )
        return resource.id, kind.id

    async def book(
        self, resource_id: UUID | None, type_id: UUID, start: datetime, *, notify: bool = True
    ) -> Appointment:
        return await self.service.book(
            TENANT,
            BookingDraft(
                record_type="order",
                record_id=ORDER,
                order_id=ORDER,
                contact_id=CONTACT,
                type_id=type_id,
                starts_at=start,
                resource_id=resource_id,
                address="1 Fixture Lane",
                notify=notify,
            ),
            PERSON,
        )


async def test_free_slots_come_from_the_branch_week_in_its_time_zone() -> None:
    rig = Rig()
    resource_id, type_id = await rig.setup()
    slots, total = await rig.service.slots(
        TENANT, type_id=type_id, first_day=MONDAY, last_day=MONDAY, branch_id=BRANCH
    )
    # 09:00 to 17:00, an hour each with 15 minutes after: 09:00, 10:15, ... 15:15.
    assert total == 6 and slots[0].starts_at == _chicago(MONDAY, 9)
    assert slots[1].starts_at == _chicago(MONDAY, 10, 15)
    assert all(s.resource_id == resource_id for s in slots)
    page, _ = await rig.service.slots(
        TENANT, type_id=type_id, first_day=MONDAY, last_day=MONDAY, limit=2, offset=5
    )
    assert len(page) == 1
    with pytest.raises(ValidationError):
        await rig.service.slots(
            TENANT, type_id=type_id, first_day=MONDAY, last_day=MONDAY + timedelta(days=40)
        )


async def test_a_booking_holds_its_seat_and_a_second_on_it_is_refused() -> None:
    rig = Rig()
    resource_id, type_id = await rig.setup()
    booked = await rig.book(resource_id, type_id, _chicago(MONDAY, 9))
    assert booked.status == "booked" and booked.seat == 1 and booked.time_zone == "America/Chicago"
    assert booked.held_until == _chicago(MONDAY, 10, 15)
    assert rig.notices.sent == [(booked.id, "confirmation")]
    with pytest.raises(ConflictError, match="taken"):
        await rig.book(resource_id, type_id, _chicago(MONDAY, 10))  # inside the buffer
    slots, _ = await rig.service.slots(
        TENANT, type_id=type_id, first_day=MONDAY, last_day=MONDAY, branch_id=BRANCH
    )
    assert _chicago(MONDAY, 9) not in [s.starts_at for s in slots]
    # The store refuses a seat held twice even when the code is bypassed.
    with pytest.raises(ConflictError):
        await rig.store.add_appointment(replace(booked, id=uuid4()))


async def test_a_resource_with_capacity_two_takes_two_at_once() -> None:
    rig = Rig()
    resource_id, type_id = await rig.setup(capacity=2)
    first = await rig.book(resource_id, type_id, _chicago(MONDAY, 9))
    second = await rig.book(resource_id, type_id, _chicago(MONDAY, 9))
    assert (first.seat, second.seat) == (1, 2)
    with pytest.raises(ConflictError):
        await rig.book(resource_id, type_id, _chicago(MONDAY, 9))


async def test_hours_holidays_and_time_off_really_block() -> None:
    rig = Rig()
    resource_id, type_id = await rig.setup()
    with pytest.raises(ValidationError, match="working hours"):
        await rig.book(resource_id, type_id, _chicago(MONDAY, 16, 30))
    with pytest.raises(ValidationError, match="working hours"):
        await rig.book(resource_id, type_id, _chicago(MONDAY - timedelta(days=1), 10))  # Sunday
    await rig.service.add_block(
        TENANT,
        USER,
        kind="holiday",
        starts_at=_chicago(MONDAY, 0),
        ends_at=_chicago(MONDAY, 23),
        reason="Fixture holiday",
        branch_id=BRANCH,
    )
    with pytest.raises(ValidationError, match="holiday"):
        await rig.book(resource_id, type_id, _chicago(MONDAY, 10))
    slots, total = await rig.service.slots(
        TENANT, type_id=type_id, first_day=MONDAY, last_day=MONDAY, branch_id=BRANCH
    )
    assert total == 0 and slots == []
    tuesday = MONDAY + timedelta(days=1)
    off = await rig.service.add_block(
        TENANT,
        USER,
        kind="time_off",
        starts_at=_chicago(tuesday, 12),
        ends_at=_chicago(tuesday, 14),
        reason="",
        resource_id=resource_id,
    )
    with pytest.raises(ValidationError, match="time off"):
        await rig.book(resource_id, type_id, _chicago(tuesday, 13))
    await rig.service.remove_block(TENANT, USER, off.id)
    assert (await rig.book(resource_id, type_id, _chicago(tuesday, 13))).status == "booked"
    # The resource's own week replaces the branch's.
    await rig.service.set_week(TENANT, "resource", resource_id, [Interval(1, time(7), time(8))])
    with pytest.raises(ValidationError, match="working hours"):
        await rig.book(resource_id, type_id, _chicago(tuesday, 9))


async def test_status_moves_follow_the_table_with_history() -> None:
    rig = Rig()
    resource_id, type_id = await rig.setup()
    booked = await rig.book(resource_id, type_id, _chicago(MONDAY, 9))
    confirmed = await rig.service.move(TENANT, booked.id, "confirmed", PERSON)
    assert confirmed.decided_by == USER
    await rig.service.move(TENANT, booked.id, "en_route", PERSON)
    done = await rig.service.move(TENANT, booked.id, "done", PERSON)
    assert done.held_until is not None  # done keeps its time
    finals: tuple[Status, ...] = ("cancelled", "no_show", "confirmed")
    for to in finals:
        with pytest.raises(ConflictError):
            await rig.service.move(TENANT, booked.id, to, PERSON, "Fixture")
    history = await rig.service.history(TENANT, booked.id)
    assert [(m.from_status, m.to_status) for m in history] == [
        (None, "booked"),
        ("booked", "confirmed"),
        ("confirmed", "en_route"),
        ("en_route", "done"),
    ]
    other = await rig.book(resource_id, type_id, _chicago(MONDAY, 11, 30))
    with pytest.raises(ValidationError, match="reason"):
        await rig.service.move(TENANT, other.id, "cancelled", PERSON)
    cancelled = await rig.service.move(TENANT, other.id, "cancelled", PERSON, "Fixture: asked")
    assert cancelled.held_until is None and cancelled.seat is None
    assert (await rig.book(resource_id, type_id, _chicago(MONDAY, 11, 30))).seat == 1
    with pytest.raises(NotFoundError):
        await rig.service.move(OTHER, booked.id, "confirmed", PERSON)


async def test_a_request_is_booked_later_and_a_reschedule_links_both_ways() -> None:
    rig = Rig()
    resource_id, type_id = await rig.setup()
    request = await rig.book(None, type_id, _chicago(MONDAY, 9))
    assert request.status == "requested" and request.held_until is None
    assert rig.notices.sent == []
    booked = await rig.service.assign(TENANT, request.id, resource_id, PERSON)
    assert booked.status == "booked" and booked.seat == 1
    new = await rig.service.reschedule(
        TENANT,
        booked.id,
        PERSON,
        starts_at=_chicago(MONDAY, 9, 0) + timedelta(days=1),
        reason="Fixture: the contact asked",
    )
    old = await rig.service.appointment(TENANT, booked.id)
    assert old.status == "rescheduled" and old.rescheduled_to == new.id and old.held_until is None
    assert new.rescheduled_from == old.id and new.status == "booked"
    assert new.address == "1 Fixture Lane" and new.contact_id == CONTACT
    # The old time is free again.
    assert (await rig.book(resource_id, type_id, _chicago(MONDAY, 9))).status == "booked"
    with pytest.raises(ConflictError):
        await rig.service.reschedule(
            TENANT, old.id, PERSON, starts_at=_chicago(MONDAY, 13), reason="Again"
        )


async def test_a_public_link_or_employee_cannot_book_the_past() -> None:
    rig = Rig()
    _resource_id, type_id = await rig.setup()
    draft = BookingDraft(
        record_type="order", record_id=ORDER, type_id=type_id, starts_at=NOW - timedelta(hours=1)
    )
    with pytest.raises(ValidationError, match="passed"):
        await rig.service.book(TENANT, draft, Booker(origin="public_link", module="intake"))
    naive = await rig.service.book(
        TENANT,
        replace(draft, starts_at=datetime(2026, 11, 30, 9, 0), branch_id=BRANCH),
        Booker(origin="employee", module="fixture"),
    )
    assert naive.starts_at == _chicago(MONDAY, 9)


async def test_reminders_go_once_and_unconfirmed_raises_one_item() -> None:
    rig = Rig()
    resource_id, type_id = await rig.setup()
    await rig.service.save_settings(
        Settings(tenant_id=TENANT, reminder_hours=120, confirm_alert_hours=120), USER
    )
    booked = await rig.book(resource_id, type_id, _chicago(MONDAY, 9))
    quiet = await rig.book(resource_id, type_id, _chicago(MONDAY, 13), notify=False)
    rig.notices.sent.clear()
    assert await rig.service.watch(TENANT) == 3  # one reminder, two unconfirmed
    assert rig.notices.sent == [(booked.id, "reminder")]
    assert {i for i, _ in rig.items.raised} == {booked.id, quiet.id}
    assert "Mon 30 Nov at 09:00" in rig.items.raised[0][1]
    assert await rig.service.watch(TENANT) == 0


async def test_settings_types_and_merges() -> None:
    rig = Rig()
    resource_id, type_id = await rig.setup()
    with pytest.raises(ConflictError):
        await rig.service.add_type(TENANT, code="del", name="Again", minutes=30, mode="phone")
    with pytest.raises(ValidationError):
        await rig.service.save_settings(Settings(tenant_id=TENANT, reminder_hours=500), USER)
    with pytest.raises(ValidationError, match="branch"):
        await rig.service.add_resource(TENANT, name="X", kind="room", branch_id=uuid4())
    booked = await rig.book(resource_id, type_id, _chicago(MONDAY, 9))
    kept = uuid4()
    await FollowContactMerges(rig.store).contact_merged(TENANT, kept, CONTACT)
    assert (await rig.service.appointment(TENANT, booked.id)).contact_id == kept
    assert [a.id for a in await rig.service.kept_for_order(TENANT, ORDER)] == [booked.id]
