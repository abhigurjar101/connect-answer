"""Coverage checked before a resupply order is made.

When a cycle is confirmed, and before its order is made, the contact's coverage is checked
with the payer of their policy in force and the service types of the items (through
`coverage`, the same check every module uses). The order is not made, and a person gets a
"Needs you" item, when:

- the coverage is not active;
- the member is not found at the payer;
- the payer changed: the contact said their insurance changed, or the payer in force is not
  the one the last released order was checked with;
- an item's replacement frequency is not met yet (its first eligible day is after today);
- the payer has not answered yet, or a person must check (it is tried again on the job).

Code decides from the check's outcome; the payer's words are kept only as the check's own
record in `coverage`. A person may release the order anyway with a reason, kept here.

On or off per client (`ReleaseSettings`): by default on when eligibility is connected.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

CheckCoverage = Literal["default", "on", "off"]
CHECK_COVERAGE: tuple[CheckCoverage, ...] = get_args(CheckCoverage)
CHECK_COVERAGE_LABEL: dict[CheckCoverage, str] = {
    "default": "On when eligibility is connected",
    "on": "On",
    "off": "Off",
}

CoverageOutcome = Literal[
    "active", "inactive", "not_found", "pending", "needs_person", "not_connected", "failed"
]
ReleaseOutcome = Literal["released", "held", "overridden"]
RELEASE_LABEL: dict[ReleaseOutcome, str] = {
    "released": "Released",
    "held": "Held",
    "overridden": "Released by a person",
}
MAX_WORDS = 500


def check_coverage_of(value: str) -> CheckCoverage:
    for known in CHECK_COVERAGE:
        if known == value:
            return known
    raise ValidationError("checking coverage is default, on or off")


@dataclass(frozen=True, slots=True)
class ReleaseSettings:
    tenant_id: UUID
    check_coverage: CheckCoverage = "default"
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    def on(self, connected: bool) -> bool:
        if self.check_coverage == "default":
            return connected
        return self.check_coverage == "on"


@dataclass(frozen=True, slots=True)
class CoverageAnswer:
    """What the coverage check said, in the shape resupply decides on."""

    outcome: CoverageOutcome
    payer_id: str = ""
    check_id: UUID | None = None
    detail: str = ""


@dataclass(frozen=True, slots=True)
class ReleaseCheck:
    """The latest check before a cycle's order, kept for the cycle's page."""

    tenant_id: UUID
    cycle_id: UUID
    enrolment_id: UUID
    checked_at: datetime
    outcome: ReleaseOutcome
    coverage: CoverageOutcome | Literal["skipped"]
    reason: str = ""
    """Why it was held, in words, without the payer's own words."""
    payer_id: str = ""
    check_id: UUID | None = None
    by: UUID | None = None
    """The person who released it anyway."""


def hold_reason(
    answer: CoverageAnswer,
    *,
    payer_now: str,
    payer_before: str,
    insurance_changed: bool,
    not_yet: Sequence[tuple[str, date]],
) -> str:
    """Why the order must wait, or "" when it may be made."""
    if insurance_changed:
        return "The contact said their insurance changed. Check the new insurance first."
    if payer_before and payer_now and payer_before != payer_now:
        return "The payer changed since the last order. Check the new payer first."
    if not_yet:
        code, day = not_yet[0]
        more = f" and {len(not_yet) - 1} more" if len(not_yet) > 1 else ""
        return f"Not due yet: {code}{more} may be sent again on {day.isoformat()}."
    if answer.outcome == "active":
        return ""
    return {
        "inactive": "The coverage is not active.",
        "not_found": "The payer did not find the member.",
        "pending": "The payer has not answered yet. It is checked again on the next run.",
        "needs_person": "The coverage needs a person to check it.",
        "not_connected": "Eligibility is not connected. Check the coverage by hand.",
        "failed": "The coverage check failed. Check it by hand.",
    }[answer.outcome]


def clean_override(reason: str) -> str:
    words = " ".join(reason.split())
    if not words:
        raise ValidationError("say why the order is released without the coverage check")
    return words[:MAX_WORDS]
