"""A technician's day: routes, their stops in order, how a stop ended, and where the
technician last was.

A route is one resource's day (a person or a vehicle) with the delivery appointments it
visits, in the order a person set. A stop is one appointment on one route; an appointment
is on at most one live route. A person orders the stops (moving one up or down, or taking
the optimiser's proposal, which is only a proposal); the optimiser orders stops by drive
time from a matrix of minutes and never moves a stop already reached. The technician
marks a stop arrived, delivered or not delivered with a reason; the stop keeps the signed
delivery ticket and a photo as documents of its record.

A stop can also be one leg of an inventory transfer: the pickup at its source location
and the drop at its destination, the drop always after the pickup on the same route.
Picking up ships the transfer and dropping off receives it, through inventory's own
service; a transfer stop has no appointment.

The technician's position is kept only while their route is started and only within
their working hours: the last position only, never a trail, cleared when the route is
finished and forgotten twelve hours after it was reported at the latest.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ConflictError, ValidationError

RouteStatus = Literal["planned", "started", "finished", "cancelled"]
ROUTE_STATUSES: tuple[RouteStatus, ...] = get_args(RouteStatus)
ROUTE_STATUS_LABEL: dict[RouteStatus, str] = {
    "planned": "Planned",
    "started": "Started",
    "finished": "Finished",
    "cancelled": "Cancelled",
}
StopStatus = Literal["waiting", "arrived", "delivered", "not_delivered", "removed"]
STOP_STATUSES: tuple[StopStatus, ...] = get_args(StopStatus)
STOP_STATUS_LABEL: dict[StopStatus, str] = {
    "waiting": "Waiting",
    "arrived": "Arrived",
    "delivered": "Delivered",
    "not_delivered": "Not delivered",
    "removed": "Taken off the route",
}
LIVE_STOP: frozenset[StopStatus] = frozenset({"waiting", "arrived", "delivered", "not_delivered"})
"""On its route (not taken off)."""
ENDED_STOP: frozenset[StopStatus] = frozenset({"delivered", "not_delivered"})
RouteSource = Literal["person", "feed"]
TransferLeg = Literal["pickup", "drop"]
LEG_LABEL: dict[TransferLeg, str] = {"pickup": "Pick up", "drop": "Drop off"}
TRANSFER_STOP_MINUTES = 10
"""The time a transfer pickup or drop takes, for the arrival times."""

NOT_DELIVERED: dict[str, str] = {
    "not_home": "No one was home",
    "refused": "The delivery was refused",
    "wrong_address": "The address was wrong",
    "no_access": "Could not get in",
    "damaged": "The equipment was damaged",
    "not_loaded": "The equipment was not on the vehicle",
    "other": "Another reason",
}
"""Why a stop was not delivered: a code and its words."""

MAX_STOPS = 60
MAX_NOTE = 500
POSITION_KEPT = timedelta(hours=12)
"""A reported position is forgotten this long after it was reported, at the latest."""


def route_status_of(value: str) -> RouteStatus:
    for status in ROUTE_STATUSES:
        if status == value:
            return status
    raise ValidationError(f"{value} is not a route status")


def stop_status_of(value: str) -> StopStatus:
    for status in STOP_STATUSES:
        if status == value:
            return status
    raise ValidationError(f"{value} is not a stop status")


def clean_note(text: str) -> str:
    note = " ".join(text.split())
    if len(note) > MAX_NOTE:
        raise ValidationError(f"a note is at most {MAX_NOTE} characters")
    return note


def reason_of(code: str) -> str:
    """The words for a reason a stop was not delivered, or a refusal."""
    if code not in NOT_DELIVERED:
        raise ValidationError("choose why it was not delivered")
    return NOT_DELIVERED[code]


@dataclass(frozen=True, slots=True)
class Route:
    id: UUID
    tenant_id: UUID
    day: date
    """The local day, in the resource's branch's time zone."""
    resource_id: UUID
    status: RouteStatus
    created_at: datetime
    updated_at: datetime
    branch_id: UUID | None = None
    created_by: UUID | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    optimized_at: datetime | None = None
    """When a person last took the optimiser's order."""
    source: RouteSource = "person"
    feed_ref: str = ""
    """The route's id in the outside route feed it came from."""

    @property
    def open(self) -> bool:
        return self.status in ("planned", "started")


@dataclass(frozen=True, slots=True)
class Stop:
    id: UUID
    tenant_id: UUID
    route_id: UUID
    appointment_id: UUID | None
    """None for a transfer stop."""
    position: int
    status: StopStatus
    created_at: datetime
    updated_at: datetime
    drive_minutes: int | None = None
    """From the stop before (or the start), when it could be worked out."""
    arrive_by: datetime | None = None
    """When the technician should get there, worked out from the order and drive times."""
    arrived_at: datetime | None = None
    finished_at: datetime | None = None
    reason_code: str = ""
    note: str = ""
    proof_document_id: UUID | None = None
    """The signed delivery ticket, kept by `documents` through the orders module."""
    photo_document_id: UUID | None = None
    by_user: UUID | None = None
    transfer_id: UUID | None = None
    """The inventory transfer this stop carries, for a pickup or a drop."""
    leg: TransferLeg | None = None

    @property
    def live(self) -> bool:
        return self.status in LIVE_STOP

    @property
    def open(self) -> bool:
        """Still to be done: waiting or arrived."""
        return self.status in ("waiting", "arrived")


@dataclass(frozen=True, slots=True)
class Position:
    """Where a technician last was, while on a started route. One per resource."""

    tenant_id: UUID
    resource_id: UUID
    user_id: UUID
    route_id: UUID
    latitude: float
    longitude: float
    reported_at: datetime
    accuracy_m: int | None = None


_ZIP = re.compile(r"\b(\d{5})(?:-\d{4})?\b")


def zip_of(address: str) -> str:
    """The last five-digit ZIP code in a one-line address, or ""."""
    found = _ZIP.findall(address)
    return found[-1] if found else ""


def check_position(latitude: float, longitude: float, accuracy_m: int | None) -> None:
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValidationError("that is not a place on Earth")
    if accuracy_m is not None and not 0 <= accuracy_m <= 100_000:
        raise ValidationError("the accuracy is 0 to 100000 metres")


def check_order(stops: Sequence[Stop], stop_ids: Sequence[UUID]) -> list[Stop]:
    """The route's live stops in the order given: every live stop once, and a stop already
    reached keeps its place before every stop still waiting."""
    live = {stop.id: stop for stop in stops if stop.live}
    if len(stop_ids) != len(live) or set(stop_ids) != set(live):
        raise ValidationError("give every stop of the route once")
    ordered = [live[stop_id] for stop_id in stop_ids]
    seen_waiting = False
    for stop in ordered:
        if stop.status == "waiting":
            seen_waiting = True
        elif seen_waiting:
            raise ConflictError("a stop already reached stays before the stops still waiting")
    picked: set[UUID] = set()
    pickups = {s.transfer_id for s in ordered if s.leg == "pickup"}
    for stop in ordered:
        if stop.transfer_id is None:
            continue
        if stop.leg == "pickup":
            picked.add(stop.transfer_id)
        elif stop.transfer_id in pickups and stop.transfer_id not in picked:
            raise ConflictError("a transfer is dropped off after it is picked up")
    return ordered


def pairs_kept(stop_ids: Sequence[UUID], stops: Sequence[Stop]) -> list[UUID]:
    """The order with each transfer's drop moved to just after its pickup when it came
    first (the optimiser does not know a drop needs its pickup)."""
    by_id = {s.id: s for s in stops}
    order = list(stop_ids)
    for stop_id in list(order):
        stop = by_id.get(stop_id)
        if stop is None or stop.leg != "drop" or stop.transfer_id is None:
            continue
        pickup = next(
            (
                i
                for i, other in enumerate(order)
                if (found := by_id.get(other)) is not None
                and found.transfer_id == stop.transfer_id
                and found.leg == "pickup"
            ),
            None,
        )
        at = order.index(stop_id)
        if pickup is not None and pickup > at:
            order.pop(at)
            order.insert(pickup, stop_id)
    return order


def moved(stop_ids: Sequence[UUID], stop_id: UUID, direction: Literal["up", "down"]) -> list[UUID]:
    """The order with one stop moved one place up or down (at an end it stays)."""
    order = list(stop_ids)
    if stop_id not in order:
        raise ValidationError("that stop is not on the route")
    at = order.index(stop_id)
    to = at - 1 if direction == "up" else at + 1
    if 0 <= to < len(order):
        order[at], order[to] = order[to], order[at]
    return order


def path_minutes(minutes: Sequence[Sequence[int]], order: Sequence[int]) -> int:
    """The drive from the start (index 0) through the stops in this order."""
    total = 0
    here = 0
    for there in order:
        total += minutes[here][there]
        here = there
    return total


def best_order(minutes: Sequence[Sequence[int]], fixed: int = 0) -> list[int]:
    """Stops 1..n in the order with the least drive time from the start (index 0), the
    route ending at the last stop: the nearest stop next, then two-stop swaps while they
    help. The first `fixed` stops (already reached) keep their places."""
    n = len(minutes) - 1
    if n <= 0:
        return []
    kept = list(range(1, fixed + 1))
    rest = set(range(fixed + 1, n + 1))
    order = list(kept)
    here = kept[-1] if kept else 0
    while rest:
        there = min(rest, key=lambda j: (minutes[here][j], j))
        order.append(there)
        rest.remove(there)
        here = there
    improved = True
    while improved:
        improved = False
        for i in range(fixed, len(order) - 1):
            for j in range(i + 1, len(order)):
                trial = order[:i] + order[i : j + 1][::-1] + order[j + 1 :]
                if path_minutes(minutes, trial) < path_minutes(minutes, order):
                    order = trial
                    improved = True
    return order


def arrivals(
    first_start: datetime,
    windows: Sequence[tuple[datetime, int]],
    drives: Sequence[int | None],
) -> list[datetime | None]:
    """When each stop is reached: no earlier than its window's start, after the drive from
    the stop before and the time spent there. `windows` is each stop's start and minutes;
    an unknown drive makes the rest unknown."""
    found: list[datetime | None] = []
    leave = first_start
    known = True
    for (start, length), drive in zip(windows, drives, strict=True):
        if drive is None or not known:
            known = False
            found.append(None)
            continue
        arrive = max(leave + timedelta(minutes=drive), start)
        found.append(arrive)
        leave = arrive + timedelta(minutes=length)
    return found


def straight_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """The great-circle distance between two points, in kilometres."""
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(h)))


@dataclass(frozen=True, slots=True)
class Suggestion:
    """A resource that could take an appointment, best first, with why."""

    resource_id: UUID
    name: str
    score: float
    reasons: tuple[str, ...]
    booked_minutes: int
    distance_km: float | None = None


def rank(candidates: Sequence[Suggestion]) -> list[Suggestion]:
    return sorted(candidates, key=lambda s: (-s.score, s.name, s.resource_id))


def score(
    *,
    same_branch: bool,
    booked_minutes: int,
    working_minutes: int,
    distance_km: float | None,
) -> tuple[float, tuple[str, ...]]:
    """A plain score out of 100 for a free resource: its branch (30), how light its day is
    (40) and how near its nearest stop that day, or its start, is (30, when the places are
    known)."""
    reasons: list[str] = []
    total = 0.0
    if same_branch:
        total += 30
        reasons.append("Works from the appointment's branch")
    room = max(working_minutes, 1)
    light = max(0.0, 1 - booked_minutes / room)
    total += 40 * light
    reasons.append(f"{booked_minutes} of {working_minutes} working minutes already booked")
    if distance_km is not None:
        total += 30 * max(0.0, 1 - distance_km / 80)
        reasons.append(f"About {distance_km:.0f} km from its nearest stop or its start")
    return round(total, 1), tuple(reasons)


# ---- the technician's phone for push notices ----------------------------------------------

PushPlatform = Literal["ios", "android"]
PUSH_PLATFORMS: tuple[PushPlatform, ...] = get_args(PushPlatform)
MAX_DEVICES = 5
"""A person's phones kept at once; registering another forgets the one seen longest ago."""
_PUSH_TOKEN = re.compile(r"^Expo(nent)?PushToken\[[A-Za-z0-9_\-]{8,200}\]$")
RouteNotice = Literal["assigned", "changed", "cancelled"]


@dataclass(frozen=True, slots=True)
class PushDevice:
    """A person's phone that takes push notices: its Expo push token. No health details
    ever go in a notice."""

    id: UUID
    tenant_id: UUID
    user_id: UUID
    token: str
    platform: PushPlatform
    created_at: datetime
    last_seen_at: datetime


def push_platform_of(value: str) -> PushPlatform:
    for platform in PUSH_PLATFORMS:
        if platform == value:
            return platform
    raise ValidationError("the phone is an iPhone (ios) or an Android phone (android)")


def check_push_token(token: str) -> str:
    cleaned = token.strip()
    if not _PUSH_TOKEN.match(cleaned):
        raise ValidationError("that is not an Expo push token")
    return cleaned


def route_notice(day: date, stops: int, what: RouteNotice) -> tuple[str, str]:
    """The title and words of a push notice about a technician's route: the day and how
    many stops, never who or where."""
    when = f"{day:%a} {day.day} {day:%b}"
    if what == "cancelled":
        return "Route cancelled", f"Your route for {when} was cancelled."
    count = f"{stops} stop" + ("" if stops == 1 else "s")
    if what == "assigned":
        return "New route", f"You have a route for {when} with {count}."
    return "Route changed", f"Your route for {when} changed. It now has {count}."
