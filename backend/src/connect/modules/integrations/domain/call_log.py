"""The integration log: one row per call to an outside service (final parity).

Each row says which service (vendor) and what was asked of it (operation), how it went,
how long it took, the request it was made in (correlation id), the HTTP status and the
error's type. Never a payload, an address, a name or anything about a patient: the adapter
gives only these fields. Rows are kept for the organization's chosen number of days, then
removed; calls made for no organization are kept for the default.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.platform.common.errors import ValidationError

KEEP_DAYS_CHOICES: tuple[int, ...] = (7, 30, 90, 180, 365)
DEFAULT_KEEP_DAYS = 30
"""Long enough to look into last month's problem; short enough to stay small."""

OUTCOMES: dict[str, str] = {
    "ok": "Worked",
    "failed": "Failed",
    "refused": "Refused",
    "not_set_up": "Not set up",
}

VENDORS: dict[str, str] = {
    "microsoft_graph": "Microsoft 365",
    "twilio": "Twilio (texts)",
    "vapi": "Vapi (voice)",
}


@dataclass(frozen=True, slots=True)
class LoggedCall:
    id: UUID
    called_at: datetime
    tenant_id: UUID | None
    vendor: str
    operation: str
    outcome: str
    duration_ms: int
    correlation_id: str
    status_code: int | None
    error_kind: str


@dataclass(frozen=True, slots=True)
class CallFilter:
    vendor: str = ""
    outcome: str = ""
    operation: str = ""
    since: datetime | None = None
    until: datetime | None = None
    correlation_id: str = ""


@dataclass(frozen=True, slots=True)
class LogSettings:
    tenant_id: UUID
    keep_days: int = DEFAULT_KEEP_DAYS
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def clean_keep_days(value: int) -> int:
    if value not in KEEP_DAYS_CHOICES:
        raise ValidationError(
            "keep the log for " + ", ".join(str(d) for d in KEEP_DAYS_CHOICES) + " days"
        )
    return value


def clean_filter(found: CallFilter) -> CallFilter:
    if found.outcome and found.outcome not in OUTCOMES:
        raise ValidationError("choose an outcome")
    if found.since and found.until and found.since > found.until:
        raise ValidationError("the start comes after the end")
    return CallFilter(
        vendor=found.vendor.strip()[:40],
        outcome=found.outcome,
        operation=found.operation.strip()[:60],
        since=found.since,
        until=found.until,
        correlation_id=found.correlation_id.strip()[:100],
    )
