"""Statement cycles, printed statements, facility invoices and balance reminders.

A statement cycle is the client's rule for sending patients statements: on a day of the
month, to every patient who owes at least a minimum, with the cycle's message and
disclaimer and the patient's aging (what is owed, split by how old the service is). A
cycle's run is prepared on its day (or when a person asks); a person then sends it, which
emails each statement through messaging (the patient's consent is asked there) and makes
the print file for the ones that go by mail. A patient who got the cycle's maximum number
of statements in a row without paying is left out, with a "Needs you" item to decide on
collections. A charge whose claim has a statement or manual hold stays off statements.

A facility invoice bills a facility (a directory place) instead of the patient or payer:
the chosen charges' balances move to the facility as ledger rows, the facility's payments
are ledger rows too, and voiding the invoice moves what is still unpaid back where it came
from.

A balance reminder goes after a statement on the days the client chose, while the patient
still owes at least the reminder minimum, has no active payment plan and no statement hold;
it goes once per statement and day, through messaging.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from connect.modules.billing.domain.money import CURRENCY, words
from connect.modules.billing.domain.sheets import WIDTH, PageBuilder, Sheet
from connect.platform.common.errors import ValidationError

AGING_BUCKETS: tuple[tuple[str, int, int | None], ...] = (
    ("Current", 0, 30),
    ("31 to 60 days", 31, 60),
    ("61 to 90 days", 61, 90),
    ("91 to 120 days", 91, 120),
    ("Over 120 days", 121, None),
)
RunStatus = Literal["prepared", "sent"]
FacilityStatus = Literal["open", "paid", "void"]
ReminderStatus = Literal["sent", "blocked", "no_address"]
MAX_MESSAGE = 500
MAX_DISCLAIMER = 2000
LINES_PER_STATEMENT_PAGE = 22


@dataclass(frozen=True, slots=True)
class Aging:
    """What is owed, in the buckets of `AGING_BUCKETS`, oldest last."""

    buckets: tuple[int, ...] = (0, 0, 0, 0, 0)

    @property
    def total_cents(self) -> int:
        return sum(self.buckets)


def aging(owed: Sequence[tuple[date, int]], today: date) -> Aging:
    """Each amount put in the bucket of its service day's age."""
    totals = [0] * len(AGING_BUCKETS)
    for day, cents in owed:
        age = (today - day).days
        for index, (_label, low, high) in enumerate(AGING_BUCKETS):
            if age >= low and (high is None or age <= high):
                totals[index] += cents
                break
        else:
            totals[0] += cents
    return Aging(tuple(totals))


@dataclass(frozen=True, slots=True)
class StatementCycle:
    id: UUID
    tenant_id: UUID
    name: str
    day_of_month: int
    """1 to 28: the day the run is prepared."""
    minimum_cents: int
    """A patient owing less gets no statement."""
    max_statements: int
    """In a row without a payment; then a person decides. 0: no limit."""
    due_in_days: int
    message: str
    """The cycle's statement message, printed above the lines."""
    disclaimer: str
    """Printed at the foot of every statement."""
    active: bool
    created_at: datetime
    updated_at: datetime
    updated_by: UUID | None = None


def check_cycle(
    *,
    name: str,
    day_of_month: int,
    minimum_cents: int,
    max_statements: int,
    due_in_days: int,
    message: str,
    disclaimer: str,
) -> tuple[str, str, str]:
    """The name, message and disclaimer, cleaned."""
    cleaned = " ".join(name.split())
    if not cleaned or len(cleaned) > 80:
        raise ValidationError("a cycle needs a name of at most 80 characters")
    if not 1 <= day_of_month <= 28:
        raise ValidationError("a cycle runs on day 1 to 28 of the month")
    if not 0 <= minimum_cents <= 1_000_000:
        raise ValidationError("the minimum is $0 to $10,000")
    if not 0 <= max_statements <= 24:
        raise ValidationError("the most statements in a row is 0 (no limit) to 24")
    if not 0 <= due_in_days <= 120:
        raise ValidationError("a statement is due in 0 to 120 days")
    said = message.strip()
    if len(said) > MAX_MESSAGE:
        raise ValidationError(f"the message can be at most {MAX_MESSAGE} characters")
    fine = disclaimer.strip()
    if len(fine) > MAX_DISCLAIMER:
        raise ValidationError(f"the disclaimer can be at most {MAX_DISCLAIMER} characters")
    return cleaned, said, fine


@dataclass(frozen=True, slots=True)
class StatementRun:
    id: UUID
    tenant_id: UUID
    cycle_id: UUID
    run_on: date
    status: RunStatus
    created_at: datetime
    statements: int = 0
    total_cents: int = 0
    skipped: int = 0
    prepared_by: UUID | None = None
    by_module: str = ""
    sent_at: datetime | None = None
    sent_by: UUID | None = None
    emailed: int = 0
    print_document_id: UUID | None = None
    """The run's print file: every statement that goes by mail, one after another."""


@dataclass(frozen=True, slots=True)
class StatementDetail:
    """What a statement of a cycle carries beyond its invoice: the aging, the cycle's
    words, and how many statements in a row the patient has had."""

    invoice_id: UUID
    tenant_id: UUID
    contact_id: UUID
    aging: Aging
    sequence: int
    run_id: UUID | None = None
    cycle_id: UUID | None = None
    message: str = ""
    disclaimer: str = ""
    insurance_cents: int = 0
    """What the patient's payers still owe, shown for information."""


@dataclass(frozen=True, slots=True)
class StatementPrint:
    id: UUID
    tenant_id: UUID
    invoice_id: UUID
    contact_id: UUID
    printed_at: datetime
    document_id: UUID | None = None
    printed_by: UUID | None = None
    run_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class FacilityLine:
    number: int
    charge_id: UUID
    contact_id: UUID
    description: str
    amount_cents: int
    from_party: Literal["insurance", "patient"]
    """Where the balance came from, and goes back to when the invoice is voided."""
    paid_cents: int = 0


@dataclass(frozen=True, slots=True)
class FacilityInvoice:
    id: UUID
    tenant_id: UUID
    number: str
    facility_id: UUID
    facility_name: str
    issued_on: date
    due_on: date
    status: FacilityStatus
    created_at: datetime
    lines: tuple[FacilityLine, ...] = ()
    currency: str = CURRENCY
    document_id: UUID | None = None
    note: str = ""
    by_user: UUID | None = None
    void_reason: str = ""

    @property
    def total_cents(self) -> int:
        return sum(x.amount_cents for x in self.lines)

    @property
    def paid_cents(self) -> int:
        return sum(x.paid_cents for x in self.lines)


@dataclass(frozen=True, slots=True)
class FacilityPayment:
    id: UUID
    tenant_id: UUID
    invoice_id: UUID
    amount_cents: int
    reference: str
    received_on: date
    created_at: datetime
    by_user: UUID | None = None


@dataclass(frozen=True, slots=True)
class BalanceReminder:
    id: UUID
    tenant_id: UUID
    invoice_id: UUID
    contact_id: UUID
    day: int
    """Days after the statement this reminder is for."""
    status: ReminderStatus
    sent_at: datetime
    owed_cents: int
    message_id: UUID | None = None


def reminder_due(
    issued_on: date, today: date, days: Sequence[int], sent: Sequence[int]
) -> int | None:
    """The latest reminder day reached and not yet sent, or None. Days missed while the
    job did not run are not sent one after another: only the latest."""
    reached = [d for d in days if (today - issued_on).days >= d]
    if not reached:
        return None
    latest = max(reached)
    return None if latest in sent or any(s >= latest for s in sent) else latest


def reminder_text(*, practice: str, number: str, owed_cents: int, currency: str, phone: str) -> str:
    """Plain words, no clinical detail."""
    who = practice or "Your provider"
    call = f" or call us at {phone}" if phone else ""
    return (
        f"{who}: a reminder that {words(owed_cents, currency)} is still owed on statement"
        f" {number}. Pay on the link we sent{call}. If you have paid, thank you."
    )


# ---- printed sheets ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Addressee:
    name: str
    line1: str = ""
    line2: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""


@dataclass(frozen=True, slots=True)
class PrintLine:
    day: date | None
    description: str
    amount_cents: int


def _address(page: PageBuilder, who: Addressee, x: float, y: float) -> None:
    page.text(x, y, who.name, size=10, bold=True)
    rows = [
        " ".join(p for p in (who.line1, who.line2) if p),
        ", ".join(p for p in (who.city, f"{who.state} {who.zip}".strip()) if p),
    ]
    for offset, row in enumerate((r for r in rows if r), start=1):
        page.text(x, y + offset * 12, row, size=10)


def _wrap(text: str, width: int) -> list[str]:
    found: list[str] = []
    for paragraph in text.splitlines() or [""]:
        line = ""
        for word in paragraph.split():
            if line and len(line) + 1 + len(word) > width:
                found.append(line)
                line = word
            else:
                line = f"{line} {word}".strip()
        found.append(line)
    return found


def document_sheet(
    *,
    title: str,
    number: str,
    issued_on: date,
    due_on: date,
    sender: Addressee,
    sender_phone: str,
    to: Addressee,
    lines: Sequence[PrintLine],
    total_cents: int,
    currency: str,
    message: str = "",
    disclaimer: str = "",
    ages: Aging | None = None,
    insurance_cents: int = 0,
    paid_cents: int = 0,
) -> Sheet:
    """A statement or an invoice: the sender and the addressee placed for a window
    envelope, the lines (more pages when they do not fit), the aging, the cycle's words
    and a stub to send back with the payment."""
    chunks = [
        list(lines[i : i + LINES_PER_STATEMENT_PAGE])
        for i in range(0, len(lines), LINES_PER_STATEMENT_PAGE)
    ] or [[]]
    pages = []
    for index, chunk in enumerate(chunks, start=1):
        page = PageBuilder()
        _address(page, sender, 54, 54)
        if sender_phone:
            page.text(54, 90, f"Phone {sender_phone}", size=9)
        page.text(380, 54, title, size=16, bold=True)
        page.text(380, 72, f"Number {number}", size=10)
        page.text(380, 86, f"Date {issued_on.strftime('%m/%d/%Y')}", size=10)
        page.text(380, 100, f"Due {due_on.strftime('%m/%d/%Y')}", size=10)
        page.text(380, 114, f"Page {index} of {len(chunks)}", size=9)
        _address(page, to, 72, 160)
        y = 236.0
        if message and index == 1:
            for row in _wrap(message, 95)[:4]:
                page.text(54, y, row, size=10)
                y += 13
            y += 6
        page.rule(54, y, WIDTH - 54, y)
        page.text(54, y + 13, "Service date", size=9, bold=True)
        page.text(140, y + 13, "Description", size=9, bold=True)
        page.text(470, y + 13, "Amount", size=9, bold=True)
        y += 20
        page.rule(54, y, WIDTH - 54, y)
        for line in chunk:
            y += 14
            page.text(54, y, line.day.strftime("%m/%d/%Y") if line.day else "", size=9)
            page.text(140, y, line.description[:60], size=9)
            page.text(470, y, words(line.amount_cents, currency), size=9)
        y += 10
        page.rule(54, y, WIDTH - 54, y)
        if index == len(chunks):
            y += 16
            if paid_cents:
                page.text(330, y, "Paid", size=10)
                page.text(470, y, words(-paid_cents, currency), size=10)
                y += 14
            page.text(330, y, "Amount due", size=11, bold=True)
            page.text(470, y, words(total_cents, currency), size=11, bold=True)
            if insurance_cents:
                y += 14
                page.text(330, y, "Still with insurance", size=9)
                page.text(470, y, words(insurance_cents, currency), size=9)
            if ages is not None:
                y += 26
                width = (WIDTH - 108) / len(AGING_BUCKETS)
                for column, (label, _low, _high) in enumerate(AGING_BUCKETS):
                    x = 54 + column * width
                    page.rect(x, y, width, 30)
                    page.text(x + 4, y + 11, label, size=8, bold=True)
                    page.text(x + 4, y + 24, words(ages.buckets[column], currency), size=9)
                y += 30
            if disclaimer:
                y += 20
                for row in _wrap(disclaimer, 110)[:8]:
                    page.text(54, y, row, size=7.5)
                    y += 10
            stub = 690.0
            page.rule(54, stub - 10, WIDTH - 54, stub - 10)
            page.text(54, stub, "Please return this part with your payment.", size=8)
            page.text(54, stub + 16, f"{title} {number}", size=10, bold=True)
            page.text(54, stub + 30, to.name, size=10)
            page.text(
                380, stub + 16, f"Amount due {words(total_cents, currency)}", size=10, bold=True
            )
            page.text(380, stub + 30, "Amount paid ________________", size=10)
            _address(page, sender, 380, stub + 52)
        pages.append(page.page())
    return Sheet(f"{title} {number}", tuple(pages))
