"""The request to the doctor over time: how many reminders, how far apart, and the dates
still to come.

The client's settings give the number of reminders and the days between them. A person
may change both for one order; the change is kept with the request edits and the client's
settings apply when it is cleared. The first fax is attempt 0, each reminder is the next
attempt, and the last reminder is the final one. When the final reminder has waited its
days with no reply, a person is asked (the escalation).

Code works out every date from what was already sent; nothing is guessed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from connect.modules.intake.domain.doctor_request import RequestEdits
from connect.platform.common.errors import ValidationError

REMINDERS = (0, 10)
REMINDER_DAYS = (1, 30)
"""The same bounds as the client's settings."""

PlannedKind = Literal["request", "reminder", "final", "escalate"]


@dataclass(frozen=True, slots=True)
class ReminderPlan:
    """How this order's request is followed up."""

    reminders: int
    days: int
    text_patient: bool
    own: bool
    """Whether a person changed the reminders or the days for this order."""


@dataclass(frozen=True, slots=True)
class PlannedStep:
    """One fax still to go, or the day a person is asked."""

    on: date
    kind: PlannedKind
    attempt: int
    """The attempt number: 0 for the request, 1 and up for reminders. For the escalation,
    the attempt after the last."""
    label: str


def moved_wait(
    wait_until: datetime, old_days: int, new_days: int, now: datetime
) -> datetime | None:
    """Where a reminder already waiting goes when the days between reminders change
    (owner decision of 1 December 2026, W8): the time the last fax went (its wait less the
    old days) plus the new days. One that is already overdue goes out on the next pass
    (now). None when the days did not change."""
    if old_days == new_days:
        return None
    moved = wait_until - timedelta(days=old_days) + timedelta(days=new_days)
    return max(moved, now)


def plan_of(edits: RequestEdits, *, reminders: int, days: int, text_patient: bool) -> ReminderPlan:
    """The order's own reminders and days when a person set them, else the client's."""
    own = edits.reminders is not None or edits.reminder_days is not None
    return ReminderPlan(
        reminders=edits.reminders if edits.reminders is not None else reminders,
        days=edits.reminder_days if edits.reminder_days is not None else days,
        text_patient=edits.text_patient if edits.text_patient is not None else text_patient,
        own=own,
    )


def clean_override(reminders: int | None, days: int | None) -> tuple[int | None, int | None]:
    """A person's reminders and days for one order, checked as the settings are."""
    if reminders is not None and not REMINDERS[0] <= reminders <= REMINDERS[1]:
        raise ValidationError(f"reminders must be between {REMINDERS[0]} and {REMINDERS[1]}")
    if days is not None and not REMINDER_DAYS[0] <= days <= REMINDER_DAYS[1]:
        raise ValidationError(
            f"days between reminders must be between {REMINDER_DAYS[0]} and {REMINDER_DAYS[1]}"
        )
    return reminders, days


def is_final(attempt: int, plan: ReminderPlan) -> bool:
    """Whether this attempt is the final reminder."""
    return 0 < attempt == plan.reminders


def schedule(sent: int, next_on: date, plan: ReminderPlan) -> tuple[PlannedStep, ...]:
    """The faxes still to go and the day a person is asked, from the next one on.

    `sent` is how many faxes went (the request and the reminders), and `next_on` the day
    the next one goes: today when nothing went yet, else the day the order wakes. With
    every reminder sent, only the escalation is left."""
    steps: list[PlannedStep] = []
    on = next_on
    for attempt in range(sent, plan.reminders + 1):
        if attempt == 0:
            steps.append(PlannedStep(on, "request", 0, "Request to the doctor"))
        elif is_final(attempt, plan):
            steps.append(PlannedStep(on, "final", attempt, f"Final reminder (reminder {attempt})"))
        else:
            steps.append(PlannedStep(on, "reminder", attempt, f"Reminder {attempt}"))
        on = on + timedelta(days=plan.days)
    steps.append(
        PlannedStep(
            on,
            "escalate",
            max(sent, plan.reminders + 1),
            "No reply after the final reminder: a person is asked",
        )
    )
    return tuple(steps)
