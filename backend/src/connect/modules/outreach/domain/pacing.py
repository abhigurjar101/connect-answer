"""The campaign sending rules, shared by the real send pass and the simulation.

One set of functions decides, for a day, which campaign emails are due and which of them
fit under the caps. The send pass (`application/sender.py`) calls `pick` on every pass with
the counts the database holds; the simulation (`domain/simulation.py`) calls the same
`pick` over a virtual calendar. So the preview cannot drift from what really happens.

Rules:
- Only on the campaign's sending days, never on its days off (holidays), and not before
  its start day. After its end day no one new starts; people already in it finish.
- Follow-ups first, oldest due first, then new contacts in file order.
- New contacts a day, emails a day (this campaign), and the organization's daily limit
  (every email Sam sends) all hold; one pass sends at most `PER_PASS`.
- A follow-up is due a number of business (or calendar) days after the actual send of
  the previous step. A failed send never moves anyone on, so the next step waits.
- After the last step and its closing wait, a contact with no reply is closed.

Pure: no database, no web framework.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID

from connect.modules.outreach.domain.campaign import DelayUnit, Policy

# Never look further than this for the next sending day (a policy with every day off).
_SEARCH = 800


def is_send_day(day: date, policy: Policy) -> bool:
    """A day the campaign may send on: one of its sending days, not a day off."""
    return day.weekday() in policy.send_days and day not in policy.holidays


def next_send_day(day: date, policy: Policy) -> date:
    """`day` itself when the campaign sends on it, else the next day it does."""
    for offset in range(_SEARCH):
        candidate = day + timedelta(days=offset)
        if is_send_day(candidate, policy):
            return candidate
    return day + timedelta(days=_SEARCH)


def add_delay(start: date, amount: int, unit: DelayUnit, policy: Policy) -> date:
    """The day a step is due, `amount` days after `start` (the day the previous step was
    actually sent). Business days are the campaign's sending days that are not days off;
    calendar days count every day, and a step due on a day off waits for the next sending
    day."""
    if amount <= 0:
        return start
    if unit == "calendar":
        return start + timedelta(days=amount)
    day = start
    counted = 0
    for _ in range(_SEARCH):
        day += timedelta(days=1)
        if is_send_day(day, policy):
            counted += 1
            if counted == amount:
                return day
    return day


@dataclass(frozen=True, slots=True)
class Pace:
    """What the rules need to know about one enrolment."""

    id: UUID
    # scheduled (no step sent yet) or in_sequence.
    state: str
    current_step: int
    next_due: date | None
    position: int
    # How many steps this enrolment's campaign version has.
    steps: int


@dataclass(frozen=True, slots=True)
class Pick:
    pace: Pace
    # The step to send: `pace.current_step + 1`.
    step: int
    first: bool


def may_start(today: date, policy: Policy) -> bool:
    if policy.start_on is not None and today < policy.start_on:
        return False
    return not (policy.end_on is not None and today > policy.end_on)


def pick(
    today: date,
    items: list[Pace],
    *,
    policy: Policy,
    new_today: int,
    total_today: int,
    room: int,
    usable: Callable[[Pace, int], bool] | None = None,
) -> list[Pick]:
    """The emails this campaign sends now. `new_today` and `total_today` count what this
    campaign already started today (sent, sending or unknown); `room` is what the
    organization's daily limit and the pass still allow. `usable` says whether a step may
    go (its copy has not expired, its tries have not stopped); unusable ones wait."""
    if room <= 0 or not is_send_day(today, policy):
        return []
    left = min(room, policy.total_per_day - total_today)
    if left <= 0:
        return []
    chosen: list[Pick] = []
    follow_ups = sorted(
        (
            item
            for item in items
            if item.state == "in_sequence"
            and item.current_step < item.steps
            and item.next_due is not None
            and item.next_due <= today
        ),
        key=lambda item: (item.next_due or today, item.position),
    )
    for item in follow_ups:
        if len(chosen) >= left:
            return chosen
        step = item.current_step + 1
        if usable is None or usable(item, step):
            chosen.append(Pick(pace=item, step=step, first=False))
    if not may_start(today, policy):
        return chosen
    new_left = policy.new_per_day - new_today
    fresh = sorted(
        (
            item
            for item in items
            if item.state == "scheduled"
            and item.current_step == 0
            and item.steps > 0
            and (item.next_due is None or item.next_due <= today)
        ),
        key=lambda item: item.position,
    )
    for item in fresh:
        if len(chosen) >= left or new_left <= 0:
            break
        if usable is None or usable(item, 1):
            chosen.append(Pick(pace=item, step=1, first=True))
            new_left -= 1
    return chosen


def due_after_send(
    sent_on: date,
    step: int,
    *,
    delays: list[tuple[int, DelayUnit]],
    closure_wait: int,
    closure_unit: DelayUnit,
    policy: Policy,
) -> date:
    """When the next thing happens after step `step` went out on `sent_on`: the next
    step's due day, or, after the last step, the day the contact is closed with no
    reply. `delays` holds each step's (delay, unit), step 1 first."""
    if step < len(delays):
        amount, unit = delays[step]
        return add_delay(sent_on, amount, unit, policy)
    return add_delay(sent_on, closure_wait, closure_unit, policy)


def closing(today: date, items: list[Pace]) -> list[Pace]:
    """Contacts that got every step and waited out the closing wait with no reply."""
    return [
        item
        for item in items
        if item.state == "in_sequence"
        and item.steps > 0
        and item.current_step >= item.steps
        and item.next_due is not None
        and item.next_due <= today
    ]


def spread(today: date, items: list[Pace], *, policy: Policy) -> dict[UUID, date]:
    """After a pause: new due days for follow-ups that became overdue, spread over the
    following sending days so the day of resuming is not a flood. Each day takes at most
    the room a day has for follow-ups (emails a day less new contacts a day, at least one).
    Returns only the enrolments whose due day changes."""
    per_day = max(policy.total_per_day - policy.new_per_day, 1)
    overdue = sorted(
        (
            item
            for item in items
            if item.state == "in_sequence"
            and item.current_step < item.steps
            and item.next_due is not None
            and item.next_due < today
        ),
        key=lambda item: (item.next_due or today, item.position),
    )
    moved: dict[UUID, date] = {}
    day = next_send_day(today, policy)
    used = 0
    for item in overdue:
        if used >= per_day:
            day = next_send_day(day + timedelta(days=1), policy)
            used = 0
        moved[item.id] = day
        used += 1
    return moved
