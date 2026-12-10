"""Invoices that arrive as files, and the work a person does on a bill beyond the three-way
match: notes, adjustments by reason, links from bill lines to the orders they were for,
closing a bill with nothing owed, and the organization's own invoice rules.

An invoice file (a PDF or a scan) may hold several invoices. Its pages are tracked: each
page waits, becomes part of a bill, or is rejected with a reason. A page is read through
the platform's document reading: what the reading proposes is a draft for a person, never
a bill by itself.

A bill line may be linked to the order (and order item) it was for, by the order's id in
the organization's orders. Any business has orders, so nothing here is medical; for a
medical supplier the order is a patient's, which is how an outside provider's invoice is
reconciled to patients' orders.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_PAGES = 500
MAX_NOTE = 2000
FILE_TYPES = frozenset({"application/pdf", "image/tiff", "image/png", "image/jpeg"})

FileStatus = Literal["received", "in_review", "done", "rejected"]
FILE_STATUSES: tuple[FileStatus, ...] = get_args(FileStatus)
PageStatus = Literal["waiting", "billed", "rejected"]
PAGE_STATUSES: tuple[PageStatus, ...] = get_args(PageStatus)
NoteKind = Literal["vendor", "bill", "po", "purchase"]
"""What a note is on; notes on a purchase order or a purchase are added through the
details service."""
NOTE_KINDS: tuple[NoteKind, ...] = get_args(NoteKind)

ADJUSTMENT_REASONS: dict[str, str] = {
    "price": "Price is not what was agreed",
    "quantity": "Quantity is not what was received",
    "not_ordered": "Not ordered",
    "damaged": "Damaged or sent back",
    "duplicate": "Billed twice",
    "discount": "Discount or rebate",
    "contract": "Contract rate",
    "other": "Other",
}

REQUIRED_FIELDS: dict[str, str] = {
    "po": "A purchase order",
    "order_links": "Every line linked to an order",
    "invoice_file": "The invoice file",
    "notes": "A note",
}
"""What an organization may require before a bill is approved."""

READ_FIELDS = (
    ("invoice_number", "The invoice or claim number the vendor gave this bill"),
    ("bill_date", "The invoice date, or the claim's date of service when there is none"),
    ("vendor_name", "The vendor's or provider's name"),
    ("total", "The total amount billed"),
    ("line", "Each billed line: description or procedure code, quantity and amount"),
)


@dataclass(frozen=True, slots=True)
class InvoiceFile:
    id: UUID
    tenant_id: UUID
    name: str
    content_type: str
    size: int
    page_count: int
    status: FileStatus
    created_at: datetime
    updated_at: datetime
    vendor_id: UUID | None = None
    by_user: UUID | None = None
    reason: str = ""


@dataclass(frozen=True, slots=True)
class InvoicePage:
    file_id: UUID
    number: int
    status: PageStatus = "waiting"
    bill_id: UUID | None = None
    reason: str = ""
    by_user: UUID | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Note:
    id: UUID
    tenant_id: UUID
    kind: NoteKind
    record_id: UUID
    text: str
    at: datetime
    by_user: UUID | None = None


@dataclass(frozen=True, slots=True)
class Adjustment:
    id: UUID
    tenant_id: UUID
    bill_id: UUID
    amount: int
    """Minor units taken off what is owed. Always above zero."""
    reason: str
    at: datetime
    line_id: UUID | None = None
    note: str = ""
    by_user: UUID | None = None


@dataclass(frozen=True, slots=True)
class OrderLink:
    id: UUID
    tenant_id: UUID
    bill_id: UUID
    bill_line_id: UUID
    order_id: UUID
    at: datetime
    order_item_id: UUID | None = None
    order_number: str = ""
    by_user: UUID | None = None


@dataclass(frozen=True, slots=True)
class InvoiceRules:
    tenant_id: UUID
    required: frozenset[str] = frozenset()
    same_amount_check: bool = True
    """Refuse a second bill from the same vendor with the same date and amount under another
    number, unless a person says it is not a duplicate."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class DraftLine:
    description: str
    quantity: int
    unit_cost: int


@dataclass(frozen=True, slots=True)
class InvoiceDraft:
    """What reading proposes for a bill: every value a claim for a person to check."""

    invoice_number: str = ""
    bill_date: date | None = None
    vendor_name: str = ""
    total: int | None = None
    lines: tuple[DraftLine, ...] = ()
    pages: tuple[int, ...] = ()
    found: tuple[tuple[str, str, int], ...] = ()
    """Each value read: its field, the words quoted from the page and the page."""


def clean_note(text: str) -> str:
    cleaned = text.strip()
    if not cleaned:
        raise ValidationError("write the note")
    if len(cleaned) > MAX_NOTE:
        raise ValidationError(f"a note is at most {MAX_NOTE} characters")
    return cleaned


def clean_reason(reason: str) -> str:
    if reason not in ADJUSTMENT_REASONS:
        raise ValidationError("choose a reason from the list")
    return reason


def clean_required(values: Iterable[str]) -> frozenset[str]:
    found = frozenset(v for v in values if v)
    unknown = sorted(found - set(REQUIRED_FIELDS))
    if unknown:
        raise ValidationError(f"{unknown[0][:30]} is not a rule")
    return found


def clean_file(name: str, content_type: str, data: bytes) -> str:
    cleaned = " ".join(name.split())[:200]
    if not cleaned:
        raise ValidationError("the file needs a name")
    if content_type not in FILE_TYPES:
        raise ValidationError("upload a PDF, TIFF, PNG or JPEG file")
    if not data:
        raise ValidationError("the file is empty")
    if len(data) > MAX_FILE_BYTES:
        raise ValidationError("the file is larger than 20 MB")
    return cleaned


def clean_pages(pages: Iterable[int], count: int) -> tuple[int, ...]:
    chosen = tuple(sorted(set(pages)))
    if not chosen:
        raise ValidationError("choose at least one page")
    if chosen[0] < 1 or chosen[-1] > count:
        raise ValidationError(f"the file has pages 1 to {count}")
    return chosen


def file_status(pages: Iterable[InvoicePage]) -> FileStatus:
    """A file is done once no page waits; rejected when every page was rejected; in review
    once some page has moved."""
    found = list(pages)
    if not found:
        return "received"
    if all(p.status == "rejected" for p in found):
        return "rejected"
    if all(p.status != "waiting" for p in found):
        return "done"
    if any(p.status != "waiting" for p in found):
        return "in_review"
    return "received"


def cents_of(text: str) -> int | None:
    """An amount as printed ("$1,234.50") in minor units, or None."""
    digits = text.replace("$", "").replace(",", "").strip()
    if not digits:
        return None
    try:
        value = float(digits)
    except ValueError:
        return None
    return round(value * 100) if value >= 0 else None


def date_of(text: str) -> date | None:
    cleaned = text.strip()
    for shape in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y", "%m-%d-%Y"):
        try:
            return datetime.strptime(cleaned, shape).date()
        except ValueError:
            continue
    return None
