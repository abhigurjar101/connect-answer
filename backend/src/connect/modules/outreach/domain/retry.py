"""Trying a failed email again, a few times, with a growing wait.

A message the provider refused (for example an address that cannot receive mail), or one
that turned out not to be in the Sent folder, may be tried again for the same lead and
step. Each failure waits longer before the next try, and after `MAX_TRIES` failures Sam
stops trying that step for that lead and says why on the lead.

Trouble with the mailbox itself (the connection refused, "Send As" missing, the provider
busy) is not the message's fault: it stops the run as before and does not count.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

MAX_TRIES = 3
# The wait after the first, second and third failure. With three tries the last one is
# never used; it is there if the limit is raised.
RETRY_WAITS: tuple[timedelta, ...] = (
    timedelta(minutes=15),
    timedelta(hours=1),
    timedelta(hours=4),
)


@dataclass(frozen=True, slots=True)
class Tries:
    """Failed tries of one step for one lead."""

    tenant_id: UUID
    lead_id: UUID
    touch: int
    tries: int
    last_error: str
    # Not tried again before this time.
    next_try_at: datetime
    # True once `MAX_TRIES` failed: never tried again by itself.
    stopped: bool

    @property
    def reason(self) -> str:
        """What the person sees on the lead once Sam has stopped trying."""
        return stopped_reason(self.last_error) if self.stopped else ""


def wait_after(tries: int) -> timedelta:
    """How long to wait after the `tries`-th failure."""
    return RETRY_WAITS[min(max(tries, 1), len(RETRY_WAITS)) - 1]


def stopped_reason(error: str) -> str:
    said = " ".join(error.split()).rstrip(".") or "the email was not accepted"
    return f"Stopped after {MAX_TRIES} failed tries: {said}."


def after_failure(
    previous: Tries | None,
    *,
    tenant_id: UUID,
    lead_id: UUID,
    touch: int,
    error: str,
    now: datetime,
) -> Tries:
    """The record after one more failure."""
    tries = (previous.tries if previous is not None else 0) + 1
    return Tries(
        tenant_id=tenant_id,
        lead_id=lead_id,
        touch=touch,
        tries=tries,
        last_error=error[:500],
        next_try_at=now + wait_after(tries),
        stopped=tries >= MAX_TRIES,
    )
