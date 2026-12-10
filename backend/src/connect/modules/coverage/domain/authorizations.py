"""Prior authorizations: one order can have several over time, each with its own status,
history, and units per billing code.

Moved from Intake in wave 1, step 6, with its rules unchanged. The first request, a
resubmission after a denial, an appeal and a renewal are each their own authorization.
Each moves through a small set of statuses; a move that makes no sense (an approval of a
cancelled request, a denial of a draft that was already decided) is refused, and the
service refuses a status written any other way. Every attempt to submit or check, every
call with the payer and every status a person records is a line in the authorization's
log.

New in step 6: the units of each billing code (HCPCS) the payer approved, how many were
used and how many remain. Using more than were approved is refused. A renewal starts with
the lines of the authorization it renews. Checks warn when an approval ends within 30
days and when more units were used than approved (possible when a person lowers the
approved units after some were used).

The payer's words (a denial reason, what it asked for) and any clinical note are sealed
by the storage.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ConflictError, ValidationError

AuthStatus = Literal[
    "drafted",
    "submitted",
    "pending",
    "approved",
    "denied",
    "more_info",
    "cancelled",
]
AUTH_STATUSES: tuple[AuthStatus, ...] = get_args(AuthStatus)
STATUS_LABEL: dict[AuthStatus, str] = {
    "drafted": "Drafted",
    "submitted": "Submitted",
    "pending": "Pending",
    "approved": "Approved",
    "denied": "Denied",
    "more_info": "More information needed",
    "cancelled": "Cancelled",
}

AuthKind = Literal["first", "resubmission", "appeal", "renewal"]
AUTH_KINDS: tuple[AuthKind, ...] = get_args(AuthKind)
KIND_LABEL: dict[AuthKind, str] = {
    "first": "First request",
    "resubmission": "Resubmission",
    "appeal": "Appeal",
    "renewal": "Renewal",
}

AuthChannel = Literal["portal", "fax", "phone"]
AUTH_CHANNELS: tuple[AuthChannel, ...] = get_args(AuthChannel)

LogChannel = Literal["portal", "fax", "phone", "email", "mail"]
"""How something in an authorization's log went: an authorization's own channel, or email
or mail for a communication a person records."""
LOG_CHANNELS: tuple[LogChannel, ...] = get_args(LogChannel)
CHANNEL_LABEL: dict[LogChannel, str] = {
    "portal": "Portal",
    "fax": "Fax",
    "phone": "Phone",
    "email": "Email",
    "mail": "Mail",
}

LogAction = Literal[
    "submitted",
    "checked",
    "call",
    "fax_sent",
    "recorded",
    "doctor_asked",
    "held",
    "sent",
    "received",
    "note",
]
LOG_ACTIONS: tuple[LogAction, ...] = get_args(LogAction)
ACTION_LABEL: dict[LogAction, str] = {
    "submitted": "Submitted",
    "checked": "Status check",
    "call": "Call with the payer",
    "fax_sent": "Packet faxed",
    "recorded": "Recorded by a person",
    "doctor_asked": "Doctor asked for more",
    "held": "Held by Shadow",
    "sent": "Sent to the payer",
    "received": "Received from the payer",
    "note": "Note",
}
COMMUNICATION_ACTIONS: tuple[LogAction, ...] = ("sent", "received", "call", "note")
"""What a person records in an authorization's communication log by hand."""

AuthSource = Literal["person", "intake", "legacy"]
"""Who added the authorization: a person on coverage's routes, the Intake employee, or a
loader of the existing product's records."""

OPEN: frozenset[AuthStatus] = frozenset({"drafted", "submitted", "pending", "more_info"})
"""Statuses of an authorization still being worked."""
WAITING: frozenset[AuthStatus] = frozenset({"submitted", "pending"})
"""Statuses in which the payer has the request and Intake checks on it."""
DECIDED: frozenset[AuthStatus] = frozenset({"approved", "denied"})
"""Statuses with the payer's decision. A new request after one is a new authorization."""

MOVES: dict[AuthStatus, frozenset[AuthStatus]] = {
    "drafted": frozenset({"submitted", "pending", "approved", "denied", "more_info", "cancelled"}),
    "submitted": frozenset({"pending", "approved", "denied", "more_info", "cancelled"}),
    "pending": frozenset({"pending", "approved", "denied", "more_info", "cancelled"}),
    "more_info": frozenset({"submitted", "pending", "approved", "denied", "cancelled"}),
    "approved": frozenset({"cancelled"}),
    "denied": frozenset({"cancelled"}),
    "cancelled": frozenset(),
}
"""Where each status may go. A draft may jump to a decision because a person may record a
decision taken by phone before anything was logged. A decision is final: a new request
(a resubmission or an appeal) is a new authorization."""

APPEAL_DAYS = 60
"""Days a payer allows for an appeal when the payer directory does not say."""
CHECK_HOURS = (4, 168)
CHECK_LIMIT = (1, 30)
EXPIRY_WARNING_DAYS = 30
"""An approval ending within this many days is warned about, as the existing product does."""
MAX_UNITS = 99999

_HCPCS = re.compile(r"^[A-Z][0-9]{4}$")


def auth_status(text: str) -> AuthStatus:
    for status in AUTH_STATUSES:
        if status == text:
            return status
    raise ValidationError("unknown authorization status")


def auth_kind(text: str) -> AuthKind:
    for kind in AUTH_KINDS:
        if kind == text:
            return kind
    return "first"


def auth_channel(text: str) -> AuthChannel:
    for channel in AUTH_CHANNELS:
        if channel == text:
            return channel
    raise ValidationError("choose portal, fax or phone")


def log_channel(text: str) -> LogChannel:
    for channel in LOG_CHANNELS:
        if channel == text:
            return channel
    return "portal"


def log_action(text: str) -> LogAction:
    for action in LOG_ACTIONS:
        if action == text:
            return action
    return "recorded"


def auth_source(text: str) -> AuthSource:
    if text == "person":
        return "person"
    if text == "legacy":
        return "legacy"
    return "intake"


def channel_of(route: str) -> AuthChannel | None:
    """How a payer takes authorizations, from its route in the payer directory. None when
    no route is set."""
    if route in ("availity", "portal"):
        return "portal"
    if route == "fax":
        return "fax"
    if route == "call":
        return "phone"
    return None


@dataclass(frozen=True, slots=True)
class Authorization:
    """One request for prior authorization of an order, and what the payer decided."""

    id: UUID
    tenant_id: UUID
    case_id: UUID | None
    """The asking module's work item: Intake's case for the order. None when a person added
    the authorization on coverage's routes."""
    order_id: UUID
    kind: AuthKind
    payer_id: str
    payer_name: str
    channel: AuthChannel
    status: AuthStatus
    created_at: datetime
    updated_at: datetime
    linked_to: UUID | None = None
    """For a resubmission or an appeal: the denied authorization it answers. For a renewal:
    the approval it renews."""
    reference: str = ""
    """The payer's reference or case number for the request."""
    number: str = ""
    """The authorization number the payer gives with an approval."""
    submitted_at: datetime | None = None
    decided_on: str = ""
    """ISO date of the payer's decision."""
    starts: str = ""
    ends: str = ""
    """ISO dates the approval covers."""
    units: int | None = None
    """Units approved, when the payer gives them for the whole request."""
    appeal_by: str = ""
    """For a denial: the last ISO day an appeal is accepted."""
    checks: int = 0
    """Status checks made since the request was submitted."""
    next_check: datetime | None = None
    asked_doctor_at: datetime | None = None
    """For "more information needed": when the doctor was asked."""
    reply_filed: bool = False
    """For "more information needed": the doctor's reply was filed on the order."""
    denial_reason: str = ""
    """The payer's words. Sealed."""
    asked_for: str = ""
    """What the payer asked for, in its words. Sealed."""
    clinical: str = ""
    """Clinical free text sent with the request. Sealed."""
    source: AuthSource = "intake"
    legacy_id: str | None = None
    """The authorization's id in the existing product, for loading it later. Never shown in
    a browser."""
    superseded_by: UUID | None = None
    """The renewal whose approval replaced this approval, which was then cancelled."""
    assignee_id: UUID | None = None
    """The person working the request (the old PAR screen's "Assign To")."""
    services: str = ""
    """The services the request covers, in the person's words."""
    authorized_by: str = ""
    """Who at the payer authorized it."""
    comments: str = ""
    """A person's comments on the request. Sealed, with the payer's words."""

    @property
    def open(self) -> bool:
        return self.status in OPEN

    def covers(self, day: date) -> bool:
        """Approved, and the day is inside its dates (an empty date is open)."""
        text = day.isoformat()
        return (
            self.status == "approved"
            and not (self.starts and self.starts > text)
            and not (self.ends and self.ends < text)
        )


@dataclass(frozen=True, slots=True)
class AuthLogLine:
    """One attempt to submit or check, one call with the payer, or one status a person
    recorded."""

    id: UUID
    tenant_id: UUID
    case_id: UUID | None
    authorization_id: UUID
    at: datetime
    channel: LogChannel
    action: LogAction
    result: str
    """What happened, in plain words. No patient detail."""
    status: AuthStatus | None = None
    """The status the authorization had after this line, when it changed or was confirmed."""
    reference: str = ""
    contact: str = ""
    """For a call: who at the payer the person spoke to. A business contact."""
    by: UUID | None = None
    """The person, or None for Intake."""
    note: str = ""
    """A person's note. Sealed."""
    portal: str = ""
    """For a submission on a portal: the portal's name, such as Availity."""
    units_requested: str = ""
    """For a submission: the units or duration asked for, in the person's words, such as
    "1 unit, 13 months"."""
    documents: tuple[str, ...] = ()
    """For a submission: the kinds of the documents that went with it, such as
    "prescription". Kinds only, never the pages' words."""
    document_pages: tuple[int, ...] = ()
    """For a submission Intake sent itself: the pages of each kind in `documents`, in the
    same order. Empty when not known (a person's logged submission)."""
    callback_on: str = ""
    """For a call: the ISO day the payer asked to be called back. The next check waits
    until then and a person is reminded."""


@dataclass(frozen=True, slots=True)
class AuthLine:
    """The units of one billing code on an authorization."""

    id: UUID
    tenant_id: UUID
    authorization_id: UUID
    hcpcs: str
    units_approved: int | None = None
    """Units the payer approved for this code. None until the payer says."""
    units_used: int = 0
    carried_from: UUID | None = None
    """On a renewal: the line of the authorization it renews."""
    source: AuthSource = "person"
    legacy_id: str | None = None
    period: Period = ""
    """When the payer approves units per month, quarter or year: the period. Empty: the
    approved units are for the whole authorization."""
    units_per_period: int | None = None
    """The units the payer allows in each period, when it gives a period."""

    @property
    def units_remaining(self) -> int | None:
        """Approved less used, never below 0. None when the approved units are not known."""
        if self.units_approved is None:
            return None
        return max(self.units_approved - self.units_used, 0)


Period = Literal["", "month", "quarter", "year"]
PERIODS: tuple[Period, ...] = get_args(Period)
PERIOD_LABEL: dict[Period, str] = {
    "": "Whole authorization",
    "month": "Month",
    "quarter": "Quarter",
    "year": "Year",
}


def auth_period(text: str) -> Period:
    for period in PERIODS:
        if period == text:
            return period
    raise ValidationError("choose a period: month, quarter, year or none")


AuthOrderHow = Literal["linked", "carried"]


@dataclass(frozen=True, slots=True)
class AuthOrder:
    """Another order the authorization covers, beside its own: linked by a person, or
    carried forward to a later order (a resupply or a re-order)."""

    tenant_id: UUID
    authorization_id: UUID
    order_id: UUID
    how: AuthOrderHow
    linked_at: datetime
    linked_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class AuthUse:
    """One use of an authorization's units of a billing code (negative: given back), for an
    order and a date of service when known. Only ever added."""

    id: UUID
    tenant_id: UUID
    authorization_id: UUID
    line_id: UUID
    hcpcs: str
    units: int
    at: datetime
    by: UUID | None = None
    order_id: UUID | None = None
    service_date: str = ""
    """ISO date of service; empty when not given (counted on the day it was recorded)."""

    @property
    def day(self) -> date:
        return date.fromisoformat(self.service_date) if self.service_date else self.at.date()


Warning = Literal["expires_soon", "expired", "over_used", "superseded"]


@dataclass(frozen=True, slots=True)
class AuthWarning:
    kind: Warning
    text: str
    hcpcs: str = ""


# ---- the moves ------------------------------------------------------------------------


def check_move(before: AuthStatus, after: AuthStatus) -> None:
    """Whether an authorization in `before` may become `after`. Staying in the same open
    status (a check that says "still pending") is allowed."""
    if after != before and after not in MOVES[before]:
        raise ValidationError(
            f"An authorization that is {STATUS_LABEL[before].lower()} cannot become "
            f"{STATUS_LABEL[after].lower()}."
        )
    if after == before and after not in OPEN:
        raise ValidationError(f"This authorization is already {STATUS_LABEL[after].lower()}.")


def move(auth: Authorization, status: AuthStatus, at: datetime, **changes: object) -> Authorization:
    """The authorization in its new status. A move the table does not allow is refused."""
    check_move(auth.status, status)
    return replace(auth, status=status, updated_at=at, **changes)  # pyright: ignore[reportArgumentType]


def received_status(auth: Authorization) -> AuthStatus:
    """The status of a request the payer has received: pending stays pending, anything
    else open becomes submitted."""
    return "pending" if auth.status == "pending" else "submitted"


def follow_up_kind(decided: Authorization) -> AuthKind:
    """The kind of a new request after a decision: a renewal after an approval, a
    resubmission after a denial."""
    return "renewal" if decided.status == "approved" else "resubmission"


def current(auths: Iterable[Authorization]) -> Authorization | None:
    """The authorization being worked now: the newest one that is not cancelled."""
    live = [auth for auth in auths if auth.status != "cancelled"]
    if not live:
        return None
    return max(live, key=lambda auth: (auth.created_at, str(auth.id)))


def newest_approved(auths: Iterable[Authorization]) -> Authorization | None:
    """The approval in force: of the approved ones, the one that ends last, then the newest."""
    approved = [auth for auth in auths if auth.status == "approved"]
    if not approved:
        return None
    return max(approved, key=lambda auth: (auth.ends, auth.decided_on, auth.created_at))


def check_settings(hours: int, limit: int) -> None:
    if not CHECK_HOURS[0] <= hours <= CHECK_HOURS[1]:
        raise ValidationError(
            f"hours between authorization checks must be between {CHECK_HOURS[0]} and "
            f"{CHECK_HOURS[1]}"
        )
    if not CHECK_LIMIT[0] <= limit <= CHECK_LIMIT[1]:
        raise ValidationError(
            f"authorization checks before a person calls must be between {CHECK_LIMIT[0]} "
            f"and {CHECK_LIMIT[1]}"
        )


def next_check(after: datetime, hours: int) -> datetime:
    return after + timedelta(hours=hours)


def checks_used_up(checks: int, limit: int) -> bool:
    """Whether a pending authorization has had all the checks it gets. Then a person calls."""
    return checks >= limit


def appeal_deadline(decided: date, days: int) -> date:
    """The last day an appeal is accepted: the decision date plus the payer's days."""
    return decided + timedelta(days=max(days, 1))


def appeal_days_left(today: date, deadline: date) -> int:
    """Days from today to the deadline. 0 on the day, negative once it has passed."""
    return (deadline - today).days


def appeal_words(left: int) -> str:
    if left < 0:
        return f"The appeal deadline passed {-left} day{'s' if left != -1 else ''} ago"
    if left == 0:
        return "Appeal by today"
    return f"{left} day{'s' if left != 1 else ''} left to appeal"


# ---- a call with the payer -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CallRecord:
    """What a person recorded about a call with the payer."""

    called_at: datetime
    contact: str
    reference: str
    outcome: AuthStatus
    note: str = ""
    number: str = ""
    starts: str = ""
    ends: str = ""
    units: int | None = None
    reason: str = ""
    """For a denial: the payer's reason."""
    asked_for: str = ""
    """For more information needed: what the payer asked for."""
    callback_on: str = ""
    """The ISO day the payer asked to be called back on, for a request still waiting."""


CALLBACK_OUTCOMES: frozenset[AuthStatus] = frozenset({"submitted", "pending"})
"""Outcomes of a call after which a call back can be set: the payer still has the request."""
MAX_CALLBACK_DAYS = 90

CALL_OUTCOMES: tuple[AuthStatus, ...] = ("submitted", "pending", "approved", "denied", "more_info")


def clean_call(record: CallRecord, now: datetime) -> CallRecord:
    """Refuse a call record that is incomplete or does not make sense."""
    if record.outcome not in CALL_OUTCOMES:
        raise ValidationError("choose what the payer said")
    contact = " ".join(record.contact.split())[:120]
    if not contact:
        raise ValidationError("say who you spoke to at the payer")
    if record.called_at > now + timedelta(minutes=5):
        raise ValidationError("the call cannot be in the future")
    if record.units is not None and not 0 < record.units <= 9999:
        raise ValidationError("approved units must be between 1 and 9999")
    if record.starts and record.ends and record.ends < record.starts:
        raise ValidationError("the end date is before the start date")
    if record.outcome == "denied" and not record.reason.strip():
        raise ValidationError("give the payer's reason for the denial")
    if record.outcome == "more_info" and not record.asked_for.strip():
        raise ValidationError("say what the payer asked for")
    callback = _iso(record.callback_on, "the call back date")
    if callback:
        if record.outcome not in CALLBACK_OUTCOMES:
            raise ValidationError(
                "a call back date goes with a request the payer still has (received or pending)"
            )
        day = date.fromisoformat(callback)
        if day < record.called_at.date():
            raise ValidationError("the call back date is before the call")
        if day > record.called_at.date() + timedelta(days=MAX_CALLBACK_DAYS):
            raise ValidationError(f"the call back date is more than {MAX_CALLBACK_DAYS} days away")
    return replace(
        record,
        callback_on=callback,
        contact=contact,
        reference=record.reference.strip()[:80],
        note=record.note.strip()[:2000],
        number=record.number.strip()[:80],
        reason=record.reason.strip()[:2000],
        asked_for=record.asked_for.strip()[:2000],
    )


@dataclass(frozen=True, slots=True)
class SubmissionDetails:
    """What a person logs about a submission they made by hand, beside its reference."""

    portal: str = ""
    units_requested: str = ""
    documents: tuple[str, ...] = ()


MAX_SUBMITTED_DOCUMENTS = 20


def clean_submission(
    details: SubmissionDetails, *, channel: AuthChannel, kinds: Iterable[str]
) -> SubmissionDetails:
    """The details checked: a portal name only for a portal submission, short words for
    the units, and documents only of the kinds the asking module knows, each once."""
    known = set(kinds)
    documents = tuple(dict.fromkeys(d.strip() for d in details.documents if d.strip()))
    if len(documents) > MAX_SUBMITTED_DOCUMENTS:
        raise ValidationError(f"choose at most {MAX_SUBMITTED_DOCUMENTS} documents")
    unknown = [d for d in documents if d not in known]
    if unknown:
        raise ValidationError("choose the documents from the list")
    portal = " ".join(details.portal.split())[:80]
    if portal and channel != "portal":
        raise ValidationError("a portal name goes with a portal submission")
    return SubmissionDetails(
        portal=portal,
        units_requested=" ".join(details.units_requested.split())[:120],
        documents=documents,
    )


def outcome_words(status: AuthStatus, *, number: str = "", ends: str = "") -> str:
    """The result of a submission or check in plain words. No patient detail."""
    if status == "approved":
        parts = ["Approved"]
        if number:
            parts.append(f"number {number}")
        if ends:
            parts.append(f"until {ends}")
        return ", ".join(parts) + "."
    if status == "denied":
        return "Denied."
    if status == "more_info":
        return "The payer needs more information."
    if status == "pending":
        return "Pending at the payer."
    if status == "submitted":
        return "Received by the payer."
    if status == "cancelled":
        return "Cancelled."
    return "Drafted."


# ---- a person's decision and the authorization's own fields ----------------------------


@dataclass(frozen=True, slots=True)
class Decision:
    """A status a person records on coverage's routes, with what goes with it."""

    status: AuthStatus
    note: str = ""
    reference: str = ""
    number: str = ""
    decided_on: str = ""
    starts: str = ""
    ends: str = ""
    units: int | None = None
    reason: str = ""
    asked_for: str = ""


def _iso(value: str, what: str) -> str:
    text = value.strip()
    if not text:
        return ""
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ValidationError(f"{what} is not a date (YYYY-MM-DD)") from None


@dataclass(frozen=True, slots=True)
class AuthDetails:
    """The working details a person keeps on a request. A field left None is kept as it
    is; `assignee_id` is changed only when `assign` is true (None then takes it off)."""

    assign: bool = False
    assignee_id: UUID | None = None
    services: str | None = None
    authorized_by: str | None = None
    comments: str | None = None


def apply_details(auth: Authorization, details: AuthDetails) -> Authorization:
    """The authorization with the details applied, trimmed to their limits."""
    return replace(
        auth,
        assignee_id=details.assignee_id if details.assign else auth.assignee_id,
        services=auth.services if details.services is None else details.services.strip()[:200],
        authorized_by=(
            auth.authorized_by
            if details.authorized_by is None
            else details.authorized_by.strip()[:120]
        ),
        comments=auth.comments if details.comments is None else details.comments.strip()[:2000],
    )


def clean_dates(starts: str, ends: str) -> tuple[str, str]:
    first, last = _iso(starts, "the start date"), _iso(ends, "the end date")
    if first and last and last < first:
        raise ValidationError("the end date is before the start date")
    return first, last


def clean_decision(decision: Decision) -> Decision:
    """A status a person records, checked: an approval needs its number and dates (as the
    existing product asks), a denial its reason, more information what was asked for."""
    starts, ends = clean_dates(decision.starts, decision.ends)
    decided_on = _iso(decision.decided_on, "the decision date")
    if decision.units is not None and not 0 < decision.units <= MAX_UNITS:
        raise ValidationError(f"approved units must be between 1 and {MAX_UNITS}")
    cleaned = replace(
        decision,
        note=decision.note.strip()[:2000],
        reference=decision.reference.strip()[:80],
        number=decision.number.strip()[:80],
        decided_on=decided_on,
        starts=starts,
        ends=ends,
        reason=decision.reason.strip()[:2000],
        asked_for=decision.asked_for.strip()[:2000],
    )
    if cleaned.status == "approved" and not (cleaned.number and cleaned.starts and cleaned.ends):
        raise ValidationError("an approval needs the authorization number, start and end dates")
    if cleaned.status == "denied" and not cleaned.reason:
        raise ValidationError("give the payer's reason for the denial")
    if cleaned.status == "more_info" and not cleaned.asked_for:
        raise ValidationError("say what the payer asked for")
    return cleaned


# ---- units ------------------------------------------------------------------------------


def clean_hcpcs(code: str) -> str:
    text = code.strip().upper()
    if not _HCPCS.match(text):
        raise ValidationError("a billing code is a letter and four digits, for example E0601")
    return text


def clean_lines(lines: Sequence[AuthLine]) -> list[AuthLine]:
    """Each billing code once, approved units 0 to 99999 or unknown, used units never
    negative, and units per period only with a period."""
    cleaned: list[AuthLine] = []
    seen: set[str] = set()
    for line in lines:
        code = clean_hcpcs(line.hcpcs)
        if code in seen:
            raise ValidationError(f"{code} is on this authorization twice")
        seen.add(code)
        if line.units_approved is not None and not 0 <= line.units_approved <= MAX_UNITS:
            raise ValidationError(f"approved units must be between 0 and {MAX_UNITS}")
        if line.units_used < 0:
            raise ValidationError("used units cannot be negative")
        period = auth_period(line.period)
        per = line.units_per_period
        if period and per is None:
            raise ValidationError(f"{code}: give the units allowed each {period}")
        if not period and per is not None:
            raise ValidationError(f"{code}: units per period need a period")
        if per is not None and not 0 <= per <= MAX_UNITS:
            raise ValidationError(f"units per period must be between 0 and {MAX_UNITS}")
        cleaned.append(replace(line, hcpcs=code, period=period))
    return cleaned


# ---- usage across orders and periods ----------------------------------------------------


def period_start(day: date, period: Period) -> date:
    """The first day of the period a day falls in. Calendar periods, as payers count them."""
    if period == "month":
        return day.replace(day=1)
    if period == "quarter":
        return day.replace(month=(day.month - 1) // 3 * 3 + 1, day=1)
    if period == "year":
        return day.replace(month=1, day=1)
    return date.min


def used_in_period(line: AuthLine, uses: Iterable[AuthUse], day: date) -> int:
    """The units of a line used in the period of a day."""
    start = period_start(day, line.period)
    return sum(
        use.units
        for use in uses
        if use.line_id == line.id and period_start(use.day, line.period) == start
    )


def check_service_day(auth: Authorization, day: date | None) -> None:
    """A date of service must be inside the authorization's dates."""
    if day is None:
        return
    text = day.isoformat()
    if (auth.starts and text < auth.starts) or (auth.ends and text > auth.ends):
        raise ConflictError(
            f"the date of service {text} is outside the authorization's dates "
            f"({auth.starts or 'open'} to {auth.ends or 'open'})"
        )


def check_period(line: AuthLine, uses: Iterable[AuthUse], units: int, day: date) -> None:
    """Using `units` more in the period of `day` stays within the units per period."""
    if not line.period or line.units_per_period is None or units <= 0:
        return
    used = used_in_period(line, uses, day)
    if used + units > line.units_per_period:
        left = max(line.units_per_period - used, 0)
        raise ConflictError(
            f"only {left} unit{'s' if left != 1 else ''} of {line.hcpcs} remain for this "
            f"{line.period} on this authorization"
        )


@dataclass(frozen=True, slots=True)
class LineUsage:
    """A line's units worked out from its uses: by order and by period."""

    hcpcs: str
    by_order: tuple[tuple[UUID | None, int], ...]
    """(order id, units used), the order None for uses not named to an order."""
    by_period: tuple[tuple[str, int, int | None], ...]
    """(first ISO day of the period, units used, units left in it), newest first. Empty
    for a line with no period."""


def usage(lines: Sequence[AuthLine], uses: Sequence[AuthUse]) -> tuple[LineUsage, ...]:
    found: list[LineUsage] = []
    for line in lines:
        mine = [use for use in uses if use.line_id == line.id]
        orders: dict[UUID | None, int] = {}
        for use in mine:
            orders[use.order_id] = orders.get(use.order_id, 0) + use.units
        periods: dict[date, int] = {}
        if line.period:
            for use in mine:
                start = period_start(use.day, line.period)
                periods[start] = periods.get(start, 0) + use.units
        per = line.units_per_period
        found.append(
            LineUsage(
                hcpcs=line.hcpcs,
                by_order=tuple((order, n) for order, n in orders.items() if n),
                by_period=tuple(
                    (start.isoformat(), n, None if per is None else max(per - n, 0))
                    for start, n in sorted(periods.items(), reverse=True)
                ),
            )
        )
    return tuple(found)


def setup_problem(auth: Authorization, day: date) -> str:
    """Why an order set up on `day` is not inside this authorization, or empty. As the
    existing product says it: the authorization must start on or before the setup day."""
    label = auth.number or "without a number"
    if auth.status != "approved":
        return f"Authorization {label} is not approved."
    text = day.isoformat()
    if auth.starts and auth.starts > text:
        return (
            f"Authorization {label} starts on {auth.starts}, after the setup on {text}; it must "
            "start on or before the setup day."
        )
    if auth.ends and auth.ends < text:
        return f"Authorization {label} ended on {auth.ends}, before the setup on {text}."
    return ""


# ---- a communication a person records ----------------------------------------------------


@dataclass(frozen=True, slots=True)
class Communication:
    """What was sent to or received from the payer, how and when, or a call or a note,
    recorded by a person in an authorization's log."""

    channel: LogChannel
    action: LogAction
    at: datetime
    what: str
    """What was sent or received, or what the call was about, in plain words."""
    contact: str = ""
    reference: str = ""
    note: str = ""


def clean_communication(record: Communication, now: datetime) -> Communication:
    if record.action not in COMMUNICATION_ACTIONS:
        raise ValidationError("choose sent, received, call or note")
    if record.channel not in LOG_CHANNELS:
        raise ValidationError("choose portal, fax, phone, email or mail")
    what = " ".join(record.what.split())[:500]
    if not what:
        raise ValidationError("say what was sent, received or talked about")
    if record.at > now + timedelta(minutes=5):
        raise ValidationError("the time cannot be in the future")
    return replace(
        record,
        what=what,
        contact=" ".join(record.contact.split())[:120],
        reference=record.reference.strip()[:80],
        note=record.note.strip()[:2000],
    )


def use_units(auth: Authorization, line: AuthLine, units: int) -> AuthLine:
    """The line after `units` more were used (a negative number gives units back). Only
    an approved authorization's units are used; never more than were approved, and never
    fewer than none."""
    if auth.status != "approved":
        raise ConflictError("units are used only on an approved authorization")
    if units == 0:
        raise ValidationError("say how many units")
    used = line.units_used + units
    if used < 0:
        raise ValidationError("more units are given back than were used")
    if line.units_approved is None:
        raise ConflictError(f"the approved units for {line.hcpcs} are not recorded yet")
    if used > line.units_approved:
        left = line.units_remaining or 0
        raise ConflictError(
            f"only {left} unit{'s' if left != 1 else ''} of {line.hcpcs} remain on this "
            "authorization"
        )
    return replace(line, units_used=used)


def carried_lines(
    renewal: Authorization, earlier: Sequence[AuthLine], make_id: Iterable[UUID]
) -> list[AuthLine]:
    """The lines a renewal starts with: each billing code of the authorization it renews,
    asking for the units approved there. Nothing is used yet; the units left on the earlier
    approval stay with it, as payers do not add them to a new approval."""
    ids = iter(make_id)
    return [
        AuthLine(
            id=next(ids),
            tenant_id=renewal.tenant_id,
            authorization_id=renewal.id,
            hcpcs=line.hcpcs,
            units_approved=line.units_approved,
            units_used=0,
            carried_from=line.id,
            source=renewal.source,
            period=line.period,
            units_per_period=line.units_per_period,
        )
        for line in earlier
    ]


def warnings(
    auth: Authorization, lines: Sequence[AuthLine], today: date
) -> tuple[AuthWarning, ...]:
    """What a person should know about an approval: it ends within 30 days or has ended,
    or a code was used more than approved."""
    found: list[AuthWarning] = []
    if auth.superseded_by is not None:
        found.append(AuthWarning("superseded", "A renewal replaced this authorization."))
    if auth.status == "approved" and auth.ends:
        left = (date.fromisoformat(auth.ends) - today).days
        if left < 0:
            found.append(AuthWarning("expired", f"The authorization ended on {auth.ends}."))
        elif left <= EXPIRY_WARNING_DAYS:
            found.append(
                AuthWarning(
                    "expires_soon",
                    f"The authorization ends in {left} day{'s' if left != 1 else ''}.",
                )
            )
    for line in lines:
        if line.units_approved is not None and line.units_used > line.units_approved:
            extra = line.units_used - line.units_approved
            found.append(
                AuthWarning(
                    "over_used",
                    f"{line.hcpcs}: {extra} unit{'s' if extra != 1 else ''} more used than "
                    "approved.",
                    line.hcpcs,
                )
            )
    return tuple(found)
