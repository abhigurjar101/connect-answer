"""A monitored device, its daily usage, each evaluation kept as a window, the settings, and
the table of status moves.

A device is a delivered item of an order, used by a contact, watched from its setup day.
Its status is monitoring, at risk, met, not met or ended. Code moves it between the first
four from each evaluation (late data may move it back); only a person ends it, with a
reason, and ended is the end. Every move is a history line.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ConflictError, ValidationError

DeviceStatus = Literal["monitoring", "at_risk", "met", "not_met", "error", "ended"]
DEVICE_STATUSES: tuple[DeviceStatus, ...] = get_args(DeviceStatus)
LIVE: frozenset[DeviceStatus] = frozenset({"monitoring", "at_risk", "met", "not_met"})
MOVES: dict[DeviceStatus, frozenset[DeviceStatus]] = {
    "monitoring": frozenset({"at_risk", "met", "not_met", "error", "ended"}),
    "at_risk": frozenset({"monitoring", "met", "not_met", "error", "ended"}),
    "met": frozenset({"monitoring", "at_risk", "not_met", "error", "ended"}),
    "not_met": frozenset({"monitoring", "at_risk", "met", "error", "ended"}),
    "error": frozenset({"monitoring", "ended"}),
    "ended": frozenset(),
}
"""Code moves a device between the first four as each evaluation says (late data may
move it back). Only a person moves one to error (its data is wrong: a wrong serial, the
wrong patient at the maker), puts it back to monitoring, or ends it."""
PERSON_MOVES: frozenset[DeviceStatus] = frozenset({"error", "ended"})
"""The moves only a person makes, each with a reason."""

DeviceIssue = Literal[
    "no_data", "ad_hoc", "therapy", "ahi", "central_apnea", "initial", "long_term", "no_issue"
]
"""The old dashboard's other buckets, worked out from what is kept:

- `no_data`: a live device in its bucket with no day of use kept in the last
  `NO_DATA_DAYS` days.
- `ad_hoc`: a live device in its bucket not linked to a maker's system: its use comes from
  reports a person gets and types or accepts as they come.
- `therapy`: the 95th percentile leak averaged over the last `ISSUE_DAYS` days is above
  `LEAK_LIMIT` litres a minute.
- `ahi`: the AHI averaged over the last `ISSUE_DAYS` days is `AHI_LIMIT` or more.
- `central_apnea`: the central apnoea index averaged likewise is `CENTRAL_LIMIT` or more.
- `initial`: met in its initial period, not under long-term tracking.
- `long_term`: met and under long-term tracking.
- `no_issue`: a live device in its bucket with use kept lately and none of the three
  therapy issues.
"""
DEVICE_ISSUES: tuple[DeviceIssue, ...] = get_args(DeviceIssue)
NO_DATA_DAYS = 3
ISSUE_DAYS = 30
LEAK_LIMIT = 24.0
AHI_LIMIT = 5.0
CENTRAL_LIMIT = 5.0

RecordSource = Literal["person", "legacy"]
UsageSource = Literal["vendor", "manual", "report", "legacy"]
Origin = Literal["person", "system"]

MAX_MINUTES = 1440
MAX_REFERENCE = 120


def device_status_of(value: str) -> DeviceStatus:
    for status in DEVICE_STATUSES:
        if status == value:
            return status
    raise ValidationError(f"{value} is not a device status")


def usage_source_of(value: str) -> UsageSource:
    if value == "vendor":
        return "vendor"
    if value == "report":
        return "report"
    return "legacy" if value == "legacy" else "manual"


def clean_reference(value: str) -> str:
    text = value.strip()
    if len(text) > MAX_REFERENCE:
        raise ValidationError(f"a reference is at most {MAX_REFERENCE} characters")
    return text


def check_minutes(minutes: int) -> int:
    if isinstance(minutes, bool) or not 0 <= minutes <= MAX_MINUTES:
        raise ValidationError(f"a day's use is 0 to {MAX_MINUTES} minutes")
    return minutes


@dataclass(frozen=True, slots=True)
class Device:
    id: UUID
    tenant_id: UUID
    contact_id: UUID
    """Kept by `contacts` (no foreign key)."""
    order_id: UUID
    """Kept by `orders` (no foreign key)."""
    item_code: str
    setup_on: date
    """The branch's local day the device was set up."""
    status: DeviceStatus
    created_at: datetime
    updated_at: datetime
    branch_id: UUID | None = None
    serial: str = ""
    """From `inventory`. Sealed where it is stored."""
    patient_reference: str = ""
    """How the device maker's system knows the contact. Sealed."""
    device_reference: str = ""
    """How the device maker's system knows the device. Sealed."""
    status_reason: str = ""
    fetched_through: date | None = None
    """The last day usage was asked of the maker's system for."""
    met_on: date | None = None
    """The last day of the window that met the pattern."""
    alerted_status: str = ""
    """The status a "Needs you" item was last raised for."""
    coached_at: datetime | None = None
    created_by: UUID | None = None
    source: RecordSource = "person"
    legacy_id: str | None = None
    maker: str = ""
    """The maker's system the device's usage comes from (`resmed`, `react_health`,
    `fake`), or empty when usage is typed from reports."""
    trial: int = 1
    """1, or 2 for a second trial started after the first was not met."""
    first_trial_id: UUID | None = None
    """The first trial's device, on a second trial."""
    removed_reason: str = ""
    """Taken out of its bucket by a person (an open order, say): still evaluated, left off
    the bucket lists and their follow-ups until put back."""
    removed_at: datetime | None = None
    enrolled_at: datetime | None = None
    """When a person added the patient and the device at the maker from here."""
    met_order_id: UUID | None = None
    """The order made when the pattern was met. Made once."""
    long_term_since: date | None = None
    """The first day of long-term tracking, after the initial period was met."""
    next_check_on: date | None = None
    """The next long-term check."""

    @property
    def live(self) -> bool:
        return self.status in LIVE

    @property
    def removed(self) -> bool:
        return bool(self.removed_reason)


@dataclass(frozen=True, slots=True)
class UsageDay:
    device_id: UUID
    day: date
    minutes: int
    source: UsageSource
    received_at: datetime


@dataclass(frozen=True, slots=True)
class Window:
    """One evaluation, kept with the rule version and the inputs. Only ever added."""

    id: UUID
    tenant_id: UUID
    device_id: UUID
    evaluated_at: datetime
    result: str
    window_start: date
    window_end: date
    days_required: int
    days_met: int
    rule_set_id: UUID | None = None
    rule_version: int = 0
    inputs: Mapping[str, Any] = field(default_factory=dict[str, Any])


@dataclass(frozen=True, slots=True)
class DeviceMove:
    id: UUID
    tenant_id: UUID
    device_id: UUID
    from_status: DeviceStatus | None
    to_status: DeviceStatus
    at: datetime
    origin: Origin = "system"
    by_user: UUID | None = None
    reason: str = ""


@dataclass(frozen=True, slots=True)
class Settings:
    tenant_id: UUID
    coaching: bool = False
    """Send a coaching message when a device is at risk. Off until a person turns it on."""
    alerts: bool = True
    """Raise a "Needs you" item for at risk and not met."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None
    follow_up_days: Mapping[str, int] = field(default_factory=dict[str, int])
    """For each bucket (a status), the days after a device enters it that a follow-up is
    due. A bucket left out (or 0) gets none."""
    order_when_met: bool = False
    """Make the follow-on order by itself when the pattern is met. Off: a person clicks
    Make order."""
    met_order_type: str = ""
    """The order type of an order made from compliance (a code of orders' list)."""
    met_order_codes: tuple[str, ...] = ()
    """The item codes of an order made when met. Empty: the device's own item code."""
    long_term: bool = False
    """Keep checking a device after its initial period was met."""
    long_term_every_days: int = 90
    long_term_orders: bool = False
    """Make an order after each long-term check that was met."""
    report_every_days: int = 0
    """Download the maker's compliance report for each connected device this often. 0: only
    when a person asks."""


def check_device_move(current: DeviceStatus, to: DeviceStatus, reason: str) -> str:
    if to == current:
        raise ConflictError(f"the device is already {to.replace('_', ' ')}")
    if to not in MOVES[current]:
        raise ConflictError(f"a device that is {current.replace('_', ' ')} is not monitored")
    cleaned = " ".join(reason.split())
    if len(cleaned) > 500:
        raise ValidationError("a reason is at most 500 characters")
    if to in PERSON_MOVES and not cleaned:
        raise ValidationError("say why")
    return cleaned


BUCKETS: tuple[DeviceStatus, ...] = ("monitoring", "at_risk", "met", "not_met")
"""The statuses that have a follow-up schedule."""
MAX_FOLLOW_UP_DAYS = 365
MAX_ORDER_CODES = 10


def clean_follow_up_days(value: Mapping[str, int]) -> dict[str, int]:
    cleaned: dict[str, int] = {}
    for key, days in value.items():
        if key not in BUCKETS:
            raise ValidationError(f"{key} is not a bucket with follow-ups")
        if isinstance(days, bool) or not 0 <= days <= MAX_FOLLOW_UP_DAYS:
            raise ValidationError(f"a follow-up is 0 to {MAX_FOLLOW_UP_DAYS} days after")
        if days:
            cleaned[key] = days
    return cleaned


def clean_codes(codes: Sequence[str]) -> tuple[str, ...]:
    cleaned = tuple(dict.fromkeys("".join(c.split()).upper() for c in codes if c.strip()))
    if len(cleaned) > MAX_ORDER_CODES:
        raise ValidationError(f"at most {MAX_ORDER_CODES} item codes")
    if any(len(c) > 20 for c in cleaned):
        raise ValidationError("an item code is at most 20 characters")
    return cleaned
