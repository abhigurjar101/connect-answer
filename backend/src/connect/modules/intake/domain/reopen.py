"""Reopening a closed order (owner decision, 1 December 2026; wireframe W2).

A manager (an owner or administrator) may reopen an order that was finished or closed, so
documents can be filed on it again and it is qualified again. Only within
`REOPEN_DAYS` of the day it closed, and always with a reason. A cancelled order is never
reopened: a new order is made instead.

Code decides every answer here. Nothing reaches outside.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.orders import Order
from connect.modules.intake.domain.queue import REOPENED_WAIT

REOPEN_DAYS = 90
"""How long after it closed an order may be reopened. A fixed rule, not a client setting."""
MAX_REASON = 1000
REOPENED = REOPENED_WAIT
"""What a reopened finished order's case waits for: a person, or documents filed on it."""


@dataclass(frozen=True, slots=True)
class ReopenRule:
    closed: bool
    """Finished or closed: something there is to reopen."""
    allowed: bool
    """A manager may reopen it now."""
    why: str
    """Plain words for the screen: why it may or may not be reopened."""
    closed_at: datetime | None = None
    until: datetime | None = None
    """The last moment it may be reopened."""


def closed_on(case: Case | None, order: Order) -> datetime | None:
    """When the order closed: the moment its status became finished, else the moment its
    Intake case was finished or closed. None when it is open."""
    if order.state != "open":
        if order.closed_at is not None:
            return order.closed_at
        return case.updated_at if case is not None else None
    if case is None or case.state not in ("done", "closed") or case.shadow:
        return None
    if case.state == "done" and case.stage == "done" and case.step_since is not None:
        return case.step_since
    return case.updated_at


def reopen_rule(case: Case | None, order: Order, now: datetime, *, manager: bool) -> ReopenRule:
    """Whether this order may be reopened now, and by whom."""
    if order.state == "cancelled":
        return ReopenRule(
            True, False, "A cancelled order cannot be reopened. Make a new order instead."
        )
    closed_at = closed_on(case, order)
    if closed_at is None:
        return ReopenRule(False, False, "The order is open.")
    until = closed_at + timedelta(days=REOPEN_DAYS)
    if now > until:
        return ReopenRule(
            True,
            False,
            f"Closed more than {REOPEN_DAYS} days ago: it can no longer be reopened. Make a "
            "new order instead.",
            closed_at,
            until,
        )
    if not manager:
        return ReopenRule(
            True,
            False,
            f"Only a manager (an owner or admin) can reopen it, within {REOPEN_DAYS} days of "
            "closing.",
            closed_at,
            until,
        )
    return ReopenRule(
        True,
        True,
        f"Can be reopened until {until.date().isoformat()} ({REOPEN_DAYS} days after it "
        "closed). A reason is required.",
        closed_at,
        until,
    )


def clean_reason(reason: str) -> str:
    """The reason, trimmed. Empty means none was given."""
    return " ".join(reason.split())[:MAX_REASON]
