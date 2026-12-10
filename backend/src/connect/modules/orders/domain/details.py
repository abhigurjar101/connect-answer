"""An order's working details (t_0085): the fields the order screens keep beside the order
itself, and each item's billing details.

Rules, in plain words:

- The details are a fixed set of named fields, each text, a longer text, a date, a number,
  yes or no, one of its choices, or the id of a person or a record (a person of the
  organization, a directory doctor or place, a CRM account, a scheduling resource, a paper
  of the order). A name that is not one of them is refused.
- An empty value removes the field. A date is an ISO date; a number is a plain number in
  its range; yes or no is "Yes" or "No".
- Each item of the order has its own details (product, units, prices, serial, spans,
  claim notes...). Details of an item the order no longer has are dropped.
- The details may hold clinical words (instructions, the DIF guide sheet), so they are
  sealed where they are kept, and a change line names the fields that changed, never
  their values.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

DetailKind = Literal["text", "long_text", "date", "number", "yes_no", "choice", "ref"]


@dataclass(frozen=True, slots=True)
class DetailField:
    label: str
    kind: DetailKind
    max_length: int = 100
    choices: tuple[str, ...] = ()
    low: float = 0
    high: float = 1_000_000


_TEXT = 100
_LONG = 2000
_REF = 36

ORDER_DETAILS: dict[str, DetailField] = {
    # Order Information
    "billing_setup_date": DetailField("Billing/Setup date", "date"),
    "referral_source_id": DetailField("Referral source", "ref", _REF),
    "delivered_by_id": DetailField("Delivered by", "ref", _REF),
    "technician_id": DetailField("Technician", "ref", _REF),
    "stat": DetailField("STAT", "yes_no"),
    "scheduling_instructions": DetailField("Order / scheduling instructions", "long_text", _LONG),
    "voucher_instructions": DetailField(
        "Voucher / delivery ticket instructions", "long_text", _LONG
    ),
    # Insurance Verification
    "insurance_verified": DetailField("Insurance verified", "yes_no"),
    # Delivery
    "delivery_tech_id": DetailField("Actual delivery tech", "ref", _REF),
    "delivery_resource_id": DetailField("Resource", "ref", _REF),
    "vgm_shipping_id": DetailField("VGM shipping id", "text", _TEXT),
    "vgm_confirmation": DetailField("VGM confirmation", "text", _TEXT),
    "vgm_delivery": DetailField("VGM delivery", "text", _TEXT),
    # Clinical Information
    "rendering_provider_id": DetailField("Primary/rendering provider", "ref", _REF),
    "facility_id": DetailField("Facility", "ref", _REF),
    "place_of_service": DetailField("Place of service", "text", 2),
    "primary_marketing_id": DetailField("Primary marketing", "ref", _REF),
    "secondary_marketing_id": DetailField("Secondary marketing", "ref", _REF),
    "doctor_signed_date": DetailField("Doctor signed date", "date"),
    "length_of_need": DetailField("Length of need (months)", "number", low=1, high=99),
    # DIF guide sheet
    "dif_kind": DetailField(
        "DIF initial / revised / recertification",
        "choice",
        choices=("Initial", "Revised", "Recertification"),
    ),
    "dif_length_of_need": DetailField("DIF length of need (months)", "number", low=1, high=99),
    "dif_tube_type": DetailField("DIF tube type", "text", _TEXT),
    "dif_line_a": DetailField("DIF line A", "text", _TEXT),
    "dif_line_b": DetailField("DIF line B", "text", _TEXT),
}
"""The order's details, by name."""

ITEM_DETAILS: dict[str, DetailField] = {
    "product_id": DetailField("Product id", "text", 40),
    "description": DetailField("Product description", "text", 200),
    "manufacturer": DetailField("Manufacturer", "text", _TEXT),
    "uom": DetailField("UOM", "text", 20),
    "billing_uom": DetailField("Billing UOM", "text", 20),
    "billing_qty": DetailField("Billing qty", "number", low=0, high=9999),
    "special_price": DetailField("Special price", "number", low=0, high=1_000_000),
    "cost": DetailField("Cost", "number", low=0, high=1_000_000),
    "serial": DetailField("Serial number", "text", 60),
    "paper_id": DetailField("Rx/CMN", "ref", _REF),
    "span_from": DetailField("Span from date", "date"),
    "span_to": DetailField("Span to date", "date"),
    "switch_reason": DetailField("Switch reason", "text", 200),
    "claim_notes": DetailField("Item claim notes", "long_text", 400),
    "accept_assignment": DetailField("Accept assignment", "yes_no"),
}
"""Each item's details, by name."""


@dataclass(frozen=True, slots=True)
class OrderDetails:
    tenant_id: UUID
    order_id: UUID
    values: Mapping[str, str] = field(default_factory=dict[str, str])
    items: Mapping[str, Mapping[str, str]] = field(default_factory=dict[str, Mapping[str, str]])
    """Each item's details, by the item's id."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def clean_detail(spec: DetailField, value: object) -> str:
    text = str(value if value is not None else "")
    text = text.strip() if spec.kind == "long_text" else " ".join(text.split())
    if not text:
        return ""
    if len(text) > spec.max_length and spec.kind not in ("date", "number", "yes_no"):
        raise ValidationError(f"{spec.label} can be at most {spec.max_length} characters")
    if spec.kind == "date":
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            raise ValidationError(f"{spec.label} is a date") from None
    if spec.kind == "number":
        try:
            number = float(text)
        except ValueError:
            raise ValidationError(f"{spec.label} is a number") from None
        if not spec.low <= number <= spec.high:
            raise ValidationError(f"{spec.label} is from {spec.low:g} to {spec.high:g}")
        return f"{number:g}" if number != int(number) else str(int(number))
    if spec.kind == "yes_no":
        if text.lower() not in ("yes", "no"):
            raise ValidationError(f"{spec.label} is yes or no")
        return text.capitalize()
    if spec.kind == "choice":
        found = next((c for c in spec.choices if c.lower() == text.lower()), None)
        if found is None:
            raise ValidationError(f"choose {spec.label} from its list")
        return found
    if spec.kind == "ref":
        try:
            return str(UUID(text))
        except ValueError:
            raise ValidationError(f"choose {spec.label} from its list") from None
    return text


def _merge(
    specs: Mapping[str, DetailField], kept: Mapping[str, str], changes: Mapping[str, object]
) -> dict[str, str]:
    merged = dict(kept)
    for key, value in changes.items():
        spec = specs.get(key)
        if spec is None:
            raise ValidationError(f"{key} is not a detail of an order")
        cleaned = clean_detail(spec, value)
        if cleaned:
            merged[key] = cleaned
        else:
            merged.pop(key, None)
    return merged


def merge_details(
    kept: OrderDetails,
    values: Mapping[str, object],
    items: Mapping[str, Mapping[str, object]],
    item_ids: frozenset[UUID],
) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """The details after a change: only the fields named change; the items' details are
    kept for the items the order still has."""
    new_values = _merge(ORDER_DETAILS, kept.values, values)
    known = {str(i) for i in item_ids}
    new_items: dict[str, dict[str, str]] = {k: dict(v) for k, v in kept.items.items() if k in known}
    for item_id, changes in items.items():
        try:
            key = str(UUID(item_id))
        except ValueError:
            raise ValidationError("that item is not on the order") from None
        if key not in known:
            raise ValidationError("that item is not on the order")
        merged = _merge(ITEM_DETAILS, new_items.get(key, {}), changes)
        if merged:
            new_items[key] = merged
        else:
            new_items.pop(key, None)
    return new_values, new_items


def changed_labels(
    before: OrderDetails, values: Mapping[str, str], items: Mapping[str, Mapping[str, str]]
) -> tuple[str, ...]:
    """The names of the fields that changed, for the change line (never their values)."""
    names = [
        ORDER_DETAILS[k].label
        for k in ORDER_DETAILS
        if before.values.get(k, "") != values.get(k, "")
    ]
    item_keys = set(before.items) | set(items)
    for key in ITEM_DETAILS:
        if any(
            before.items.get(i, {}).get(key, "") != items.get(i, {}).get(key, "") for i in item_keys
        ):
            names.append(ITEM_DETAILS[key].label)
    return tuple(names)
