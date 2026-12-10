"""A dated dry run of a campaign: what would go out each day, and to whom.

It runs the send pass's own rules (`domain/pacing.py`: sending days, days off, caps,
follow-ups first, business-day waits from the actual previous send, closing) over a
virtual calendar, pass by pass, as the scheduler would. Nothing is saved and nothing is
sent. A "what if" can say that a contact replies after a given step; that contact then
stops, exactly as a real reply stops them.

The organization's daily limit is shared with everything else Sam sends; the simulation
counts only this campaign, so `other_per_day` can reserve room for other sending.

Pure: no database, no web framework.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from uuid import UUID

from connect.modules.outreach.domain.campaign import DelayUnit, Policy
from connect.modules.outreach.domain.pacing import (
    Pace,
    closing,
    due_after_send,
    is_send_day,
    pick,
)
from connect.modules.outreach.domain.schedule import PER_PASS

MAX_DAYS = 120


@dataclass(frozen=True, slots=True)
class Day:
    day: date
    sending_day: bool
    first: int
    follow_up: int

    @property
    def total(self) -> int:
        return self.first + self.follow_up


@dataclass(frozen=True, slots=True)
class Timeline:
    key: UUID
    # (step, day) for each email this contact would get.
    sends: tuple[tuple[int, date], ...]
    # in_sequence, scheduled, replied or completed_no_reply at the end of the run.
    outcome: str
    finished_on: date | None = None


@dataclass(frozen=True, slots=True)
class Simulation:
    days: tuple[Day, ...]
    timelines: tuple[Timeline, ...]
    peak: int
    peak_day: date | None
    total: int
    # Contacts not yet started when the run ends.
    not_started: int
    # Sentences about what would hold sending back, such as a cap reached.
    notes: tuple[str, ...] = field(default_factory=tuple)


@dataclass
class _Live:
    pace: Pace
    sends: list[tuple[int, date]]
    outcome: str = ""
    finished_on: date | None = None


def simulate(
    *,
    start: date,
    days: int,
    contacts: list[Pace],
    policy: Policy,
    delays: list[tuple[int, DelayUnit]],
    closure_wait: int,
    closure_unit: DelayUnit,
    daily_cap: int,
    other_per_day: int = 0,
    replies_after: dict[UUID, int] | None = None,
    expired_from: dict[int, date] | None = None,
) -> Simulation:
    """Run the campaign for `days` days from `start`. `contacts` are the enrolments as they
    stand (usually all scheduled). `replies_after` maps a contact to the step after which
    they reply. `expired_from` maps a step to the first day its copy is no longer valid:
    that step is held from then, as the real pass holds it."""
    days = max(1, min(days, MAX_DAYS))
    replies = replies_after or {}
    expired = expired_from or {}
    live = {item.id: _Live(pace=item, sends=[]) for item in contacts}
    calendar: list[Day] = []
    held_expired = False
    capped_days = 0
    for offset in range(days):
        today = start + timedelta(days=offset)
        # Close those whose closing wait is over, as the pass does first.
        for item in closing(today, [entry.pace for entry in live.values() if not entry.outcome]):
            entry = live[item.id]
            entry.outcome = "completed_no_reply"
            entry.finished_on = today
            entry.pace = replace(entry.pace, state="completed_no_reply")
        first = follow = 0
        if is_send_day(today, policy):
            room_day = max(daily_cap - other_per_day, 0)
            while True:
                room = min(room_day - (first + follow), PER_PASS)

                def usable(pace: Pace, step: int, today: date = today) -> bool:
                    stop = expired.get(step)
                    return stop is None or today < stop

                chosen = pick(
                    today,
                    [entry.pace for entry in live.values() if not entry.outcome],
                    policy=policy,
                    new_today=first,
                    total_today=first + follow,
                    room=room,
                    usable=usable,
                )
                if not chosen:
                    break
                for choice in chosen:
                    entry = live[choice.pace.id]
                    entry.sends.append((choice.step, today))
                    if choice.first:
                        first += 1
                    else:
                        follow += 1
                    if replies.get(choice.pace.id) == choice.step:
                        entry.outcome = "replied"
                        entry.finished_on = today
                        entry.pace = replace(entry.pace, state="replied", current_step=choice.step)
                        continue
                    entry.pace = replace(
                        entry.pace,
                        state="in_sequence",
                        current_step=choice.step,
                        next_due=due_after_send(
                            today,
                            choice.step,
                            delays=delays,
                            closure_wait=closure_wait,
                            closure_unit=closure_unit,
                            policy=policy,
                        ),
                    )
            if first + follow >= min(policy.total_per_day, room_day) and first + follow > 0:
                capped_days += 1
            if any(today >= stop for stop in expired.values()):
                held_expired = True
        calendar.append(
            Day(day=today, sending_day=is_send_day(today, policy), first=first, follow_up=follow)
        )
    timelines = tuple(
        Timeline(
            key=entry.pace.id,
            sends=tuple(entry.sends),
            outcome=entry.outcome or entry.pace.state,
            finished_on=entry.finished_on,
        )
        for entry in sorted(live.values(), key=lambda entry: entry.pace.position)
    )
    peak_day = max(calendar, key=lambda item: item.total) if calendar else None
    notes: list[str] = []
    if capped_days:
        notes.append(
            f"On {capped_days} day{'s' if capped_days != 1 else ''} the daily limit is reached, "
            "so some emails wait a day."
        )
    if held_expired:
        notes.append("Some emails pass their valid-until date and are held from then.")
    return Simulation(
        days=tuple(calendar),
        timelines=timelines,
        peak=peak_day.total if peak_day else 0,
        peak_day=peak_day.day if peak_day and peak_day.total else None,
        total=sum(item.total for item in calendar),
        not_started=sum(1 for entry in live.values() if not entry.sends and not entry.outcome),
        notes=tuple(notes),
    )
