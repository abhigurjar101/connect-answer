"""What the old Inventory screens kept about a vendor or a purchase order besides the
record itself: a vendor's company type, website, contact name and fax; a purchase order's
branch, shipping terms and cost, the warehouse it is shipped to and a note for it, a billing
address, the quantities returned and cancelled on each line, and each tracking number's
carrier and note.

The details are kept as one object per record and changed whole. Every change is kept in
the details' change history, which is only added to. Company type and shipping terms are
codes of the client's payables lists.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from connect.modules.payables.domain.records import PurchaseOrder
from connect.platform.common.errors import ValidationError

DetailKind = Literal["vendor", "po"]
DetailAction = Literal["added", "changed"]
CARRIERS = ("", "ups", "usps", "fedex", "other")
MAX_COST = 10**11
MAX_NOTE = 1000
_URL = re.compile(r"^(https?://)?[^\s/$.?#][^\s]*\.[^\s]+$")


def _text(value: str, limit: int, what: str) -> str:
    cleaned = " ".join(value.split())
    if len(cleaned) > limit:
        raise ValidationError(f"{what} is at most {limit} characters")
    return cleaned


@dataclass(frozen=True, slots=True)
class VendorDetails:
    company_type: str = ""
    website: str = ""
    contact_name: str = ""
    fax: str = ""


def clean_vendor_details(details: VendorDetails) -> VendorDetails:
    website = details.website.strip()
    if website and (len(website) > 200 or not _URL.match(website)):
        raise ValidationError("that is not a website address")
    return VendorDetails(
        company_type=_text(details.company_type, 40, "a company type"),
        website=website,
        contact_name=_text(details.contact_name, 120, "a contact name"),
        fax=_text(details.fax, 25, "a fax number"),
    )


@dataclass(frozen=True, slots=True)
class BillingAddress:
    line1: str = ""
    line2: str = ""
    city: str = ""
    region: str = ""
    postal_code: str = ""


@dataclass(frozen=True, slots=True)
class LineCounts:
    """What came of one line besides receiving: units sent back to the vendor after they
    were received, and units the vendor will not send."""

    po_line_id: UUID
    returned: int = 0
    cancelled: int = 0


@dataclass(frozen=True, slots=True)
class TrackingNote:
    number: str
    carrier: str = ""
    """ups, usps, fedex or other; blank: worked out from the number when tracked."""
    notes: str = ""
    added_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class PoDetails:
    branch_id: UUID | None = None
    shipping_terms: str = ""
    shipping_cost: int | None = None
    """Minor units of the order's currency; None: not known."""
    location_id: UUID | None = None
    """The inventory location it is shipped to, and received into by default."""
    warehouse_notes: str = ""
    billing: BillingAddress = BillingAddress()
    same_as_billing: bool = False
    """The ship-to address is the billing address."""
    lines: tuple[LineCounts, ...] = ()
    tracking: tuple[TrackingNote, ...] = ()


def clean_po_details(
    details: PoDetails, po: PurchaseOrder, before: PoDetails, now: datetime
) -> PoDetails:
    """Checks the details against the order: a line's returned units are at most what was
    received, its cancelled units at most what is still to come; a tracking note is for a
    number the order has. A tracking number seen for the first time is stamped `now`."""
    cost = details.shipping_cost
    if cost is not None and (isinstance(cost, bool) or not 0 <= cost <= MAX_COST):
        raise ValidationError("that shipping cost is out of range")
    lines = {line.id: line for line in po.lines}
    counts: list[LineCounts] = []
    seen: set[UUID] = set()
    for entry in details.lines:
        line = lines.get(entry.po_line_id)
        if line is None:
            raise ValidationError("a line is not on this purchase order")
        if entry.po_line_id in seen:
            raise ValidationError(f"line {line.line_no} is given twice")
        seen.add(entry.po_line_id)
        if entry.returned < 0 or entry.cancelled < 0:
            raise ValidationError("returned and cancelled are not below zero")
        if entry.returned > line.received:
            raise ValidationError(
                f"line {line.line_no}: return at most the {line.received} received"
            )
        if entry.cancelled > line.quantity - line.received:
            raise ValidationError(
                f"line {line.line_no}: cancel at most the {line.quantity - line.received} to come"
            )
        if entry.returned or entry.cancelled:
            counts.append(entry)
    stamped = {note.number: note.added_at for note in before.tracking}
    notes: list[TrackingNote] = []
    for note in details.tracking:
        number = note.number.strip()
        if number not in po.tracking:
            raise ValidationError(f"{number} is not a tracking number of this order")
        if note.carrier not in CARRIERS:
            raise ValidationError("a carrier is UPS, USPS, FedEx or other")
        notes.append(
            TrackingNote(
                number=number,
                carrier=note.carrier,
                notes=_text(note.notes, MAX_NOTE, "a note"),
                added_at=stamped.get(number) or now,
            )
        )
    for number in po.tracking:
        if number not in {note.number for note in notes}:
            notes.append(TrackingNote(number=number, added_at=stamped.get(number) or now))
    billing = details.billing
    return PoDetails(
        branch_id=details.branch_id,
        shipping_terms=_text(details.shipping_terms, 40, "shipping terms"),
        shipping_cost=cost,
        location_id=details.location_id,
        warehouse_notes=_text(details.warehouse_notes, 500, "a warehouse note"),
        billing=BillingAddress(
            line1=_text(billing.line1, 120, "an address line"),
            line2=_text(billing.line2, 120, "an address line"),
            city=_text(billing.city, 60, "a city"),
            region=_text(billing.region, 60, "a state"),
            postal_code=_text(billing.postal_code, 20, "a ZIP code"),
        ),
        same_as_billing=details.same_as_billing,
        lines=tuple(counts),
        tracking=tuple(notes),
    )


def kept_tracking(details: PoDetails, po: PurchaseOrder) -> PoDetails:
    """The details with tracking notes only for the numbers the order still has."""
    numbers = set(po.tracking)
    return PoDetails(
        branch_id=details.branch_id,
        shipping_terms=details.shipping_terms,
        shipping_cost=details.shipping_cost,
        location_id=details.location_id,
        warehouse_notes=details.warehouse_notes,
        billing=details.billing,
        same_as_billing=details.same_as_billing,
        lines=details.lines,
        tracking=tuple(note for note in details.tracking if note.number in numbers),
    )


@dataclass(frozen=True, slots=True)
class DetailChange:
    """One change of a record's details. Only ever added."""

    id: UUID
    tenant_id: UUID
    kind: DetailKind
    record_id: UUID
    at: datetime
    action: DetailAction
    fields: dict[str, tuple[str, str]]
    by_user: UUID | None = None


def differences(
    before: Mapping[str, object], after: Mapping[str, object]
) -> dict[str, tuple[str, str]]:
    def text(value: object) -> str:
        return "" if value is None else str(value)

    return {
        name: (text(before.get(name)), text(value))
        for name, value in after.items()
        if text(before.get(name)) != text(value)
    }


# ---- as kept ------------------------------------------------------------------------------


def _str(raw: Mapping[str, Any], key: str) -> str:
    value = raw.get(key)
    return value if isinstance(value, str) else ""


def _int(raw: Mapping[str, Any], key: str) -> int | None:
    value = raw.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _uuid(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def _time(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) and value else None
    except ValueError:
        return None


def vendor_details_of(raw: Mapping[str, Any] | None) -> VendorDetails:
    data = raw or {}
    return VendorDetails(
        company_type=_str(data, "company_type"),
        website=_str(data, "website"),
        contact_name=_str(data, "contact_name"),
        fax=_str(data, "fax"),
    )


def vendor_details_data(details: VendorDetails) -> dict[str, Any]:
    return {
        "company_type": details.company_type,
        "website": details.website,
        "contact_name": details.contact_name,
        "fax": details.fax,
    }


def po_details_of(raw: Mapping[str, Any] | None) -> PoDetails:
    data = raw or {}
    billing = data.get("billing")
    address = billing if isinstance(billing, dict) else {}
    lines: list[LineCounts] = []
    for entry in data.get("lines") or []:
        line_id = _uuid(entry.get("po_line_id")) if isinstance(entry, dict) else None
        if line_id is not None and isinstance(entry, dict):
            lines.append(
                LineCounts(
                    po_line_id=line_id,
                    returned=_int(entry, "returned") or 0,
                    cancelled=_int(entry, "cancelled") or 0,
                )
            )
    notes: list[TrackingNote] = []
    for entry in data.get("tracking") or []:
        if isinstance(entry, dict) and _str(entry, "number"):
            notes.append(
                TrackingNote(
                    number=_str(entry, "number"),
                    carrier=_str(entry, "carrier"),
                    notes=_str(entry, "notes"),
                    added_at=_time(entry.get("added_at")),
                )
            )
    return PoDetails(
        branch_id=_uuid(data.get("branch_id")),
        shipping_terms=_str(data, "shipping_terms"),
        shipping_cost=_int(data, "shipping_cost"),
        location_id=_uuid(data.get("location_id")),
        warehouse_notes=_str(data, "warehouse_notes"),
        billing=BillingAddress(
            line1=_str(address, "line1"),
            line2=_str(address, "line2"),
            city=_str(address, "city"),
            region=_str(address, "region"),
            postal_code=_str(address, "postal_code"),
        ),
        same_as_billing=data.get("same_as_billing") is True,
        lines=tuple(lines),
        tracking=tuple(notes),
    )


def po_details_data(details: PoDetails) -> dict[str, Any]:
    billing = details.billing
    return {
        "branch_id": str(details.branch_id) if details.branch_id else None,
        "shipping_terms": details.shipping_terms,
        "shipping_cost": details.shipping_cost,
        "location_id": str(details.location_id) if details.location_id else None,
        "warehouse_notes": details.warehouse_notes,
        "billing": {
            "line1": billing.line1,
            "line2": billing.line2,
            "city": billing.city,
            "region": billing.region,
            "postal_code": billing.postal_code,
        },
        "same_as_billing": details.same_as_billing,
        "lines": [
            {"po_line_id": str(x.po_line_id), "returned": x.returned, "cancelled": x.cancelled}
            for x in details.lines
        ],
        "tracking": [
            {
                "number": x.number,
                "carrier": x.carrier,
                "notes": x.notes,
                "added_at": x.added_at.isoformat() if x.added_at else None,
            }
            for x in details.tracking
        ],
    }


def vendor_fields(details: VendorDetails) -> dict[str, object]:
    return {
        "company type": details.company_type,
        "website": details.website,
        "contact name": details.contact_name,
        "fax": details.fax,
    }


def po_fields(details: PoDetails, line_numbers: Mapping[UUID, int]) -> dict[str, object]:
    billing = details.billing
    found: dict[str, object] = {
        "branch": details.branch_id,
        "shipping terms": details.shipping_terms,
        "shipping cost": details.shipping_cost,
        "warehouse": details.location_id,
        "warehouse notes": details.warehouse_notes,
        "billing address": ", ".join(
            x
            for x in (
                billing.line1,
                billing.line2,
                billing.city,
                billing.region,
                billing.postal_code,
            )
            if x
        ),
        "same as billing address": details.same_as_billing,
    }
    for entry in details.lines:
        number = line_numbers.get(entry.po_line_id, 0)
        found[f"line {number} returned"] = entry.returned
        found[f"line {number} cancelled"] = entry.cancelled
    for note in details.tracking:
        found[f"tracking {note.number} carrier"] = note.carrier
        found[f"tracking {note.number} notes"] = note.notes
    return found
