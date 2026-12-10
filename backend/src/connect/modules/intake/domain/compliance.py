"""The compliance monitor: what is about to run out on the orders a client supplies.

Four lists. Authorizations ending soon, prescriptions expiring soon, clinical notes due
under the client's own rule, and device usage due. Code decides every date; nothing is
asked of a model.

What the order holds today decides the dates:

- Authorization: the end date of the approved authorization in force, the one that ends
  last. An older order with no authorization records uses the single end date kept on the
  order.
- Prescription: the signed date, or else the order date, plus the length of need in
  months. Lifetime (99) and an unknown length never expire.
- Clinical notes: the client's rule, every N months for chosen HCPCS codes, from the last
  fax with chart notes for the patient, or else from when the order was made. Off by
  default.
- Usage: no device data source is connected, so this list is always empty.
"""

from __future__ import annotations

import calendar
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

ComplianceList = Literal["authorization", "prescription", "notes", "usage"]
COMPLIANCE_LISTS: tuple[ComplianceList, ...] = get_args(ComplianceList)
LIST_LABEL: dict[ComplianceList, str] = {
    "authorization": "Authorizations ending soon",
    "prescription": "Prescriptions expiring soon",
    "notes": "Clinical notes due",
    "usage": "Usage due",
}
WHAT: dict[ComplianceList, str] = {
    "authorization": "Prior authorization",
    "prescription": "Prescription",
    "notes": "Clinical notes",
    "usage": "Usage report",
}
LIFETIME = 99

ComplianceStatus = Literal["overdue", "renewal_due", "expiring", "upcoming", "scheduled"]
STATUS_LABEL: dict[ComplianceStatus, str] = {
    "overdue": "Overdue",
    "renewal_due": "Renewal due",
    "expiring": "Expiring",
    "upcoming": "Upcoming",
    "scheduled": "Scheduled",
}
ComplianceAction = Literal["renew", "request_rx", "fax_request", "view"]
ACTION: dict[ComplianceList, ComplianceAction] = {
    "authorization": "renew",
    "prescription": "request_rx",
    "notes": "fax_request",
    "usage": "view",
}
"""The main action of each list: start a renewal of the authorization, ask the doctor for
a new prescription, fax a request for clinical notes, or open the order."""
ACTION_LABEL: dict[ComplianceAction, str] = {
    "renew": "Start renewal",
    "request_rx": "Request new Rx",
    "fax_request": "Fax request",
    "view": "View",
}
QUEUED = "compliance_queued:"
"""The mark on an order's case for a row put in the queue, followed by the row's key."""


DUE_DAYS = 14
"""Days before the end at which a row becomes Renewal due or Expiring, unless the client
sets its own (decision P31)."""
DUE_DAYS_MAX = 120
DUE_LISTS: tuple[ComplianceList, ...] = ("authorization", "prescription", "notes")
"""The lists the Renewal due / Expiring days apply to. Usage is Scheduled."""


def row_status(kind: ComplianceList, left: int, due_days: int) -> ComplianceStatus:
    """The row's status, from its days left and its list. Past the date: Overdue. Usage is
    collected on a schedule: Scheduled. Within the client's `due_days` of the end (at least
    1 day): Renewal due for an authorization, Expiring for the others. Further out, but
    within the look-ahead: Upcoming."""
    if left < 0:
        return "overdue"
    if kind == "usage":
        return "scheduled"
    if left <= max(due_days, 1):
        return "renewal_due" if kind == "authorization" else "expiring"
    return "upcoming"


@dataclass(frozen=True, slots=True)
class ComplianceRules:
    """The client's settings for the monitor."""

    soon_days: Mapping[ComplianceList, int]
    """How many days ahead counts as soon, per list."""
    notes_every_months: int = 0
    """Clinical notes are needed every this many months. 0 switches the rule off."""
    notes_hcpcs: tuple[str, ...] = ()
    """The HCPCS codes the notes rule is for."""
    due_days: int = DUE_DAYS
    """Days before the end at which a row becomes Renewal due (authorizations) or Expiring
    (prescriptions, notes). Never more than the look-ahead of those lists."""


def default_soon() -> dict[ComplianceList, int]:
    return {name: 30 for name in COMPLIANCE_LISTS}


def check_rules(rules: ComplianceRules) -> None:
    for name, days in rules.soon_days.items():
        if not 1 <= days <= 365:
            raise ValidationError(f"days ahead for {LIST_LABEL[name].lower()} must be 1 to 365")
    if not 1 <= rules.due_days <= DUE_DAYS_MAX:
        raise ValidationError(
            f"days before the end for Renewal due or Expiring must be 1 to {DUE_DAYS_MAX}"
        )
    for name in DUE_LISTS:
        ahead = rules.soon_days.get(name, 30)
        if rules.due_days > ahead:
            raise ValidationError(
                f"days before the end for Renewal due or Expiring cannot be more than the "
                f"{ahead} days ahead for {LIST_LABEL[name].lower()}"
            )
    if not 0 <= rules.notes_every_months <= 24:
        raise ValidationError("clinical notes every N months must be between 0 and 24")
    if rules.notes_every_months and not rules.notes_hcpcs:
        raise ValidationError("choose the HCPCS codes the clinical notes rule is for")


def add_months(day: date, months: int) -> date:
    """The same day `months` later; the last day of the month when that day does not exist."""
    total = day.month - 1 + months
    year, month = day.year + total // 12, total % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def iso_day(text: str) -> date | None:
    try:
        return date.fromisoformat(text.strip()) if text.strip() else None
    except ValueError:
        return None


def prescription_ends(signed: str, ordered: str, length_of_need: int | None) -> date | None:
    """When a prescription runs out: its date plus the length of need. None when the length
    is unknown or lifetime, or there is no date."""
    start = iso_day(signed) or iso_day(ordered)
    if start is None or length_of_need is None or length_of_need >= LIFETIME:
        return None
    if length_of_need < 1:
        return None
    return add_months(start, length_of_need)


def notes_due(last: date, every_months: int) -> date:
    return add_months(last, every_months)


def days_left(today: date, due: date) -> int:
    """Days from today to the date. 0 on the day, negative once it has passed."""
    return (due - today).days


def is_soon(left: int, soon_days: int) -> bool:
    """Within the look-ahead, or already past."""
    return left <= soon_days


def left_words(left: int) -> str:
    if left < 0:
        return f"Overdue {-left} day{'s' if left != -1 else ''}"
    if left == 0:
        return "Today"
    return f"{left} day{'s' if left != 1 else ''}"


@dataclass(frozen=True, slots=True)
class OrderFacts:
    """What the monitor reads from one active order."""

    case_id: UUID
    order_id: UUID
    order_number: str
    patient_id: UUID
    patient: str
    """Initials only."""
    codes: tuple[str, ...]
    made_on: date
    authorization_number: str = ""
    authorization_ends: str = ""
    """The single end date on the order. Used only when `approvals` is empty."""
    approvals: tuple[tuple[str, str], ...] = ()
    """Each approved authorization of the order: its number and its ISO end date."""
    signed_date: str = ""
    order_date: str = ""
    length_of_need: int | None = None
    doctor: str = ""


@dataclass(frozen=True, slots=True)
class ComplianceRow:
    kind: ComplianceList
    key: str
    """Names the row: the list, the order and the date. A new date is a new row."""
    case_id: UUID
    order_id: UUID
    order_number: str
    patient: str
    codes: tuple[str, ...]
    what: str
    reference: str
    due: date
    days_left: int
    last_sent: datetime | None = None
    times_asked: int = 0
    """How many requests for this row went to the doctor."""
    status: ComplianceStatus = "upcoming"
    queued: bool = False
    """A person put the request for this row in the queue, to send later with others."""


AUTO_ASK_LIMIT = 3
"""Requests the background pass sends for one row. Then a person decides."""
AUTO_STOP_OVERDUE_DAYS = 60
"""The background pass stops asking for a row overdue longer than this: the order has most
likely ended, and a person decides."""


def authorization_in_force(order: OrderFacts) -> tuple[str, date | None]:
    """The number and end date of the approval that counts: of the order's approved
    authorizations, the one that ends last. An order with none recorded uses its own
    single end date, as orders made before authorizations were recorded do."""
    dated = [(ends, number) for number, text in order.approvals if (ends := iso_day(text))]
    if dated:
        ends, number = max(dated)
        return number, ends
    return order.authorization_number, iso_day(order.authorization_ends)


def row_key(name: ComplianceList, order_id: UUID, due: date) -> str:
    return f"{name}:{order_id}:{due.isoformat()}"


def compliance_rows(
    orders: Sequence[OrderFacts],
    rules: ComplianceRules,
    today: date,
    *,
    notes_seen: Mapping[UUID, date],
    last_sent: Mapping[str, datetime],
    times_asked: Mapping[str, int] | None = None,
    queued: frozenset[str] = frozenset(),
) -> dict[ComplianceList, list[ComplianceRow]]:
    """The four lists, soonest first. `notes_seen` is the last day chart notes came in for
    each patient. `last_sent` is when a request was last sent for each row key, and
    `times_asked` how many were sent."""
    asked = times_asked or {}
    found: dict[ComplianceList, list[ComplianceRow]] = {name: [] for name in COMPLIANCE_LISTS}
    wanted = {code.strip().upper() for code in rules.notes_hcpcs if code.strip()}

    def add(name: ComplianceList, order: OrderFacts, due: date, reference: str) -> None:
        left = days_left(today, due)
        soon = rules.soon_days.get(name, 30)
        if not is_soon(left, soon):
            return
        key = row_key(name, order.order_id, due)
        found[name].append(
            ComplianceRow(
                kind=name,
                key=key,
                case_id=order.case_id,
                order_id=order.order_id,
                order_number=order.order_number,
                patient=order.patient,
                codes=order.codes,
                what=WHAT[name],
                reference=reference,
                due=due,
                days_left=left,
                last_sent=last_sent.get(key),
                times_asked=asked.get(key, 0),
                status=row_status(name, left, min(rules.due_days, soon)),
                queued=key in queued,
            )
        )

    for order in orders:
        number, ends = authorization_in_force(order)
        if ends is not None:
            add("authorization", order, ends, number)
        rx = prescription_ends(order.signed_date, order.order_date, order.length_of_need)
        if rx is not None:
            add("prescription", order, rx, order.doctor)
        if rules.notes_every_months and wanted & set(order.codes):
            last = notes_seen.get(order.patient_id, order.made_on)
            add(
                "notes",
                order,
                notes_due(max(last, order.made_on), rules.notes_every_months),
                f"Every {rules.notes_every_months} months",
            )
    for rows in found.values():
        rows.sort(key=lambda row: (row.due, row.order_number))
    return found


def request_line(row: ComplianceRow) -> str:
    """What the doctor is asked for, one line, for the request and the order status form."""
    codes = ", ".join(row.codes) or "this order"
    ends = f"{row.due:%b} {row.due.day}, {row.due.year}"
    if row.kind == "authorization":
        return f"Updated records to renew the prior authorization for {codes} (it ends {ends})"
    if row.kind == "prescription":
        return f"A new signed prescription for {codes} (the current one ends {ends})"
    return f"Clinical notes from the last visit for {codes} (due {ends})"


def may_send_again(last: datetime | None, now: datetime, interval_days: int) -> bool:
    """A row is asked of the doctor at most once in each reminder interval."""
    return last is None or now - last >= timedelta(days=interval_days)


def may_ask_automatically(row: ComplianceRow, now: datetime, interval_days: int) -> bool:
    """Whether the background pass may ask for this row now: not within the interval, not
    after `AUTO_ASK_LIMIT` requests, and not once it is overdue by more than
    `AUTO_STOP_OVERDUE_DAYS`. A person can still ask by hand."""
    return (
        may_send_again(row.last_sent, now, interval_days)
        and row.times_asked < AUTO_ASK_LIMIT
        and row.days_left >= -AUTO_STOP_OVERDUE_DAYS
    )
