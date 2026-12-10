"""Automatic assignment by shift with storage in memory: who is on shift (a shift past
midnight included), the round robin, starting with the waiting items, a new item given in
turn, stopping with and without taking items back (never one reassigned by hand), and the
log. All people are invented."""

from __future__ import annotations

import builtins
from dataclasses import replace
from datetime import UTC, datetime, time
from uuid import UUID

import pytest

from connect.modules.workqueue.application.rotation import RotationService
from connect.modules.workqueue.domain.rotation import (
    LogEntry,
    Rotation,
    Shift,
    next_person,
    on_shift,
)
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
BOSS = UUID("33333333-3333-4333-8333-333333333330")
ANN = UUID("33333333-3333-4333-8333-333333333331")
BEN = UUID("33333333-3333-4333-8333-333333333332")
CAL = UUID("33333333-3333-4333-8333-333333333333")
STRANGER = UUID("33333333-3333-4333-8333-333333333339")
QUEUE = "intake_fax"
ZONE = "America/New_York"
# A Wednesday, 10:00 in New York.
WEDNESDAY_10 = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)
WEEKDAYS = (1, 2, 3, 4, 5)


def _fax(number: int) -> UUID:
    return UUID(int=0xF000 + number)


class MemoryRotationStore:
    def __init__(self) -> None:
        self.shift_rows: dict[tuple[str, UUID], Shift] = {}
        self.rotations: dict[str, Rotation] = {}
        self.entries: list[LogEntry] = []

    async def shifts(self, tenant_id: UUID, queue: str) -> builtins.list[Shift]:
        return [s for (q, _u), s in self.shift_rows.items() if q == queue]

    async def save_shift(self, shift: Shift) -> Shift:
        found = self.shift_rows.get((shift.queue, shift.user_id))
        kept = replace(shift, id=found.id) if found else shift
        self.shift_rows[(shift.queue, shift.user_id)] = kept
        return kept

    async def rotation(self, tenant_id: UUID, queue: str, *, lock: bool = False) -> Rotation | None:
        return self.rotations.get(queue)

    async def save_rotation(self, rotation: Rotation) -> None:
        self.rotations[rotation.queue] = rotation

    async def add_log(self, entry: LogEntry) -> None:
        self.entries.append(entry)

    async def log(self, tenant_id: UUID, queue: str, *, limit: int) -> builtins.list[LogEntry]:
        return list(reversed(self.entries))[:limit]

    async def given_since(
        self, tenant_id: UUID, queue: str, since: datetime
    ) -> builtins.list[LogEntry]:
        return [e for e in self.entries if e.action == "assigned" and e.at >= since]


class Faxes:
    """The queue's records: who has each, and which are still open."""

    label = "Incoming faxes"

    def __init__(self) -> None:
        self.assigned: dict[UUID, UUID | None] = {}
        self.closed: set[UUID] = set()
        self.workers = {ANN, BEN, CAL}

    async def waiting(self, tenant_id: UUID) -> builtins.list[UUID]:
        return [
            fax
            for fax, person in self.assigned.items()
            if person is None and fax not in self.closed
        ]

    async def give(self, tenant_id: UUID, record_id: UUID, to: UUID) -> bool:
        if self.assigned.get(record_id) is not None or record_id in self.closed:
            return False
        self.assigned[record_id] = to
        return True

    async def take_back(self, tenant_id: UUID, record_id: UUID, from_user: UUID) -> bool:
        if self.assigned.get(record_id) != from_user or record_id in self.closed:
            return False
        self.assigned[record_id] = None
        return True

    async def may_take(self, tenant_id: UUID, user_id: UUID) -> bool:
        return user_id in self.workers


class Members:
    async def role(self, tenant_id: UUID, user_id: UUID) -> str | None:
        return None if user_id == STRANGER else "member"


class Clock:
    def __init__(self) -> None:
        self.at = WEDNESDAY_10

    def __call__(self) -> datetime:
        return self.at


def _world() -> tuple[RotationService, MemoryRotationStore, Faxes, Clock]:
    store, faxes, clock = MemoryRotationStore(), Faxes(), Clock()
    count = iter(range(1, 100000))
    service = RotationService(
        store, Members(), {QUEUE: faxes}, now=clock, new_id=lambda: UUID(int=next(count))
    )
    return service, store, faxes, clock


async def _shift(service: RotationService, person: UUID, **kwargs: object) -> Shift:
    days = kwargs.get("days", WEEKDAYS)
    starts = kwargs.get("starts", time(8, 0))
    ends = kwargs.get("ends", time(17, 0))
    active = kwargs.get("active", True)
    assert isinstance(days, tuple) and isinstance(starts, time) and isinstance(ends, time)
    return await service.save_shift(
        TENANT,
        BOSS,
        QUEUE,
        user_id=person,
        days=[int(day) for day in days],  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        starts=starts,
        ends=ends,
        active=bool(active),
    )


def _shift_of(person: UUID, days: tuple[int, ...], starts: time, ends: time) -> Shift:
    return Shift(UUID(int=person.int + 1), TENANT, QUEUE, person, days, starts, ends)


def test_who_is_on_shift_and_a_shift_past_midnight() -> None:
    day = _shift_of(ANN, WEEKDAYS, time(8), time(17))
    night = _shift_of(BEN, (3,), time(22), time(6))
    assert on_shift([day, night], WEDNESDAY_10, ZONE) == [ANN]
    # Thursday 02:00 in New York: Ben's Wednesday night shift still runs.
    thursday_2 = datetime(2026, 12, 3, 7, 0, tzinfo=UTC)
    assert on_shift([day, night], thursday_2, ZONE) == [BEN]
    # Wednesday 23:00: Ben's shift began.
    assert on_shift([day, night], datetime(2026, 12, 3, 4, 0, tzinfo=UTC), ZONE) == [BEN]
    off = replace(day, active=False)
    assert on_shift([off], WEDNESDAY_10, ZONE) == []


def test_round_robin_goes_to_the_next_person() -> None:
    people = [ANN, BEN, CAL]
    assert next_person(people, None) == ANN
    assert next_person(people, ANN) == BEN
    assert next_person(people, CAL) == ANN
    # The last person went off shift: the one after them in order.
    assert next_person([ANN, CAL], BEN) == CAL
    assert next_person([], ANN) is None


async def test_a_shift_is_for_one_of_the_people_who_may_work_the_queue() -> None:
    service, store, faxes, _clock = _world()
    with pytest.raises(ValidationError, match="not one of your"):
        await _shift(service, STRANGER)
    faxes.workers.discard(CAL)
    with pytest.raises(ValidationError, match="cannot work"):
        await _shift(service, CAL)
    with pytest.raises(ValidationError, match="that queue"):
        await service.shifts(TENANT, "unknown_queue")
    first = await _shift(service, ANN)
    again = await _shift(service, ANN, ends=time(18, 0))
    assert first.id == again.id and len(store.shift_rows) == 1
    assert [e.action for e in store.entries] == ["shift_saved", "shift_saved"]


async def test_start_gives_waiting_faxes_in_turn_and_new_ones_after() -> None:
    service, store, faxes, _clock = _world()
    with pytest.raises(ValidationError, match="shift"):
        await service.start(TENANT, BOSS, QUEUE, time_zone=ZONE, give_waiting=False)
    await _shift(service, ANN)
    await _shift(service, BEN)
    await _shift(service, CAL, days=(6, 7))
    faxes.assigned = {_fax(1): None, _fax(2): None, _fax(3): None}
    started = await service.start(TENANT, BOSS, QUEUE, time_zone=ZONE, give_waiting=True)
    assert started.given == 3 and started.rotation.running
    assert [faxes.assigned[_fax(n)] for n in (1, 2, 3)] == [ANN, BEN, ANN]
    assert await service.give_new(TENANT, QUEUE, _fax(4)) == BEN
    with pytest.raises(ConflictError):
        await service.start(TENANT, BOSS, QUEUE, time_zone=ZONE, give_waiting=False)
    actions = [e.action for e in store.entries if e.action != "shift_saved"]
    assert actions == ["started", "assigned", "assigned", "assigned", "assigned"]


async def test_nobody_on_shift_or_stopped_gives_nothing() -> None:
    service, _store, _faxes, clock = _world()
    assert await service.give_new(TENANT, QUEUE, _fax(1)) is None
    await _shift(service, ANN)
    await service.start(TENANT, BOSS, QUEUE, time_zone=ZONE, give_waiting=False)
    clock.at = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)  # a Saturday
    assert await service.give_new(TENANT, QUEUE, _fax(1)) is None


async def test_stop_takes_back_only_what_the_rotation_gave_and_a_person_did_not_move() -> None:
    service, store, faxes, _clock = _world()
    await _shift(service, ANN)
    await _shift(service, BEN)
    faxes.assigned = {_fax(1): None, _fax(2): None, _fax(3): None}
    await service.start(TENANT, BOSS, QUEUE, time_zone=ZONE, give_waiting=True)
    faxes.assigned[_fax(2)] = CAL  # reassigned by hand
    faxes.closed.add(_fax(3))  # done
    stopped = await service.stop(TENANT, BOSS, QUEUE, take_back=True)
    assert stopped.taken_back == 1 and not stopped.rotation.running
    assert faxes.assigned == {_fax(1): None, _fax(2): CAL, _fax(3): ANN}
    assert store.entries[-1].action == "stopped" and store.entries[-2].action == "released"
    with pytest.raises(ConflictError):
        await service.stop(TENANT, BOSS, QUEUE, take_back=False)


async def test_stop_can_keep_every_assignment() -> None:
    service, _store, faxes, _clock = _world()
    await _shift(service, ANN)
    faxes.assigned = {_fax(1): None}
    await service.start(TENANT, BOSS, QUEUE, time_zone=ZONE, give_waiting=True)
    stopped = await service.stop(TENANT, BOSS, QUEUE, take_back=False)
    assert stopped.taken_back == 0 and faxes.assigned[_fax(1)] == ANN
    log = await service.log(TENANT, QUEUE)
    assert log[0].action == "stopped" and log[0].detail == "Assignments kept"


async def test_a_time_zone_must_be_known() -> None:
    service, _store, _faxes, _clock = _world()
    await _shift(service, ANN)
    with pytest.raises(ValidationError, match="time zone"):
        await service.start(TENANT, BOSS, QUEUE, time_zone="Mars/Base", give_waiting=False)
