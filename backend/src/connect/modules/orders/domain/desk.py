"""The order desk (t_0079): buckets, field-level change history, calls, confirmations, note
rules, custom fields, the soft delete of a draft, and the duplicate warning.

Rules, in plain words:

- A bucket is a saved filter over every order of the organization (statuses, types,
  branch, assignee, owner, warehouse, approval, purpose), counted on the orders dashboard.
- A save writes one change line per field that changed, with the value before and after.
  The medical part is named, never its words.
- One call runs per person at a time. A call is at most 12 hours; stopping it keeps its
  length in whole seconds.
- An order of one type may allow only some note types, and a note type only some
  reasons. With no rule for the order type, the rules for every type apply; with none at
  all, any note type and reason of the lists may be used.
- A custom field is text, a number, a date, yes or no, or one of its choices. A required
  field may not be left empty when the order's field values are saved.
- Delete (decision of 3 December 2026, safest default): only a draft is deleted, and only
  by a person with `orders.delete`, with a reason. A draft is an open or on-hold order a
  person made, with no items, no documents, no paperwork, no forms, no stock held and no
  claim. Deleting cancels it (with its history line and a system note) and hides it from
  the lists; nothing is removed. Any other order is cancelled instead.
- The same order type open (open or on hold) for the same contact is a duplicate: a person
  confirms before a second one is made.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, fields
from datetime import date, datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.modules.orders.domain.orders import (
    APPROVALS,
    PURPOSES,
    STATUSES,
    Approval,
    Order,
    OrderPurpose,
    OrderStatus,
)
from connect.platform.common.errors import ConflictError, ValidationError

MAX_BUCKETS = 30
MAX_BUCKET_NAME = 60
MAX_CALL = timedelta(hours=12)
MAX_CALL_NOTE = 500
MAX_DELETE_REASON = 500
MAX_FIELDS = 40
MAX_VALUE = 500
MAX_CHOICES = 30
OPEN_STATUSES: tuple[OrderStatus, ...] = ("open", "on_hold")
ORDER_RECORD = "order"
"""How the platform's edit locks and the work queue name an order."""

_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


# ---- buckets ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BucketFilter:
    """What a bucket holds. Empty: any."""

    statuses: tuple[OrderStatus, ...] = ()
    order_types: tuple[str, ...] = ()
    branch_id: UUID | None = None
    assignee_id: UUID | None = None
    unassigned: bool = False
    owner_id: UUID | None = None
    warehouse_id: UUID | None = None
    approval: Approval | None = None
    purpose: OrderPurpose | None = None


@dataclass(frozen=True, slots=True)
class Bucket:
    id: UUID
    tenant_id: UUID
    name: str
    filters: BucketFilter
    position: int
    created_at: datetime
    updated_at: datetime
    created_by: UUID | None = None
    updated_by: UUID | None = None


def clean_bucket_name(value: str) -> str:
    name = " ".join(value.split())
    if not name:
        raise ValidationError("give the bucket a name")
    if len(name) > MAX_BUCKET_NAME:
        raise ValidationError(f"a bucket's name can be at most {MAX_BUCKET_NAME} characters")
    return name


def clean_filter(
    *,
    statuses: Sequence[str] = (),
    order_types: Sequence[str] = (),
    branch_id: UUID | None = None,
    assignee_id: UUID | None = None,
    unassigned: bool = False,
    owner_id: UUID | None = None,
    warehouse_id: UUID | None = None,
    approval: str = "",
    purpose: str = "",
) -> BucketFilter:
    chosen: list[OrderStatus] = []
    for value in statuses:
        for status in STATUSES:
            if status == value:
                if status not in chosen:
                    chosen.append(status)
                break
        else:
            raise ValidationError(f"{value} is not an order status")
    if assignee_id is not None and unassigned:
        raise ValidationError("a bucket is for one person or for nobody, not both")
    found_approval: Approval | None = None
    for each in APPROVALS:
        if each and each == approval:
            found_approval = each
    if approval and found_approval is None:
        raise ValidationError("the approval is pending, approved or rejected")
    found_purpose: OrderPurpose | None = None
    for each_purpose in PURPOSES:
        if each_purpose == purpose:
            found_purpose = each_purpose
    if purpose and found_purpose is None:
        raise ValidationError("an order is for a delivery, a pickup or an exchange")
    types = tuple(dict.fromkeys(t.strip() for t in order_types if t.strip()))
    return BucketFilter(
        statuses=tuple(chosen),
        order_types=types,
        branch_id=branch_id,
        assignee_id=assignee_id,
        unassigned=unassigned,
        owner_id=owner_id,
        warehouse_id=warehouse_id,
        approval=found_approval,
        purpose=found_purpose,
    )


def filter_json(where: BucketFilter) -> dict[str, object]:
    def text(value: UUID | None) -> str | None:
        return str(value) if value is not None else None

    return {
        "statuses": list(where.statuses),
        "order_types": list(where.order_types),
        "branch_id": text(where.branch_id),
        "assignee_id": text(where.assignee_id),
        "unassigned": where.unassigned,
        "owner_id": text(where.owner_id),
        "warehouse_id": text(where.warehouse_id),
        "approval": where.approval or "",
        "purpose": where.purpose or "",
    }


def filter_of(data: Mapping[str, object]) -> BucketFilter:
    """A stored filter. A value that no longer reads is dropped, never refused."""

    def uid(key: str) -> UUID | None:
        value = data.get(key)
        try:
            return UUID(str(value)) if value else None
        except ValueError:
            return None

    def texts(key: str) -> list[str]:
        value = data.get(key)
        return [str(v) for v in value] if isinstance(value, list) else []  # pyright: ignore[reportUnknownVariableType]

    statuses = [s for s in texts("statuses") if s in STATUSES]
    return clean_filter(
        statuses=statuses,
        order_types=texts("order_types"),
        branch_id=uid("branch_id"),
        assignee_id=uid("assignee_id"),
        unassigned=bool(data.get("unassigned")) and uid("assignee_id") is None,
        owner_id=uid("owner_id"),
        warehouse_id=uid("warehouse_id"),
        approval=str(data.get("approval") or "") if data.get("approval") in APPROVALS else "",
        purpose=str(data.get("purpose") or "") if data.get("purpose") in PURPOSES else "",
    )


# ---- field-level change history ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FieldChange:
    id: UUID
    tenant_id: UUID
    order_id: UUID
    at: datetime
    field: str
    before: str = ""
    after: str = ""
    by_user: UUID | None = None
    by_module: str = ""


FIELD_LABEL: dict[str, str] = {
    "contact_id": "Contact",
    "status": "Status",
    "order_type": "Order type",
    "branch_id": "Branch",
    "order_date": "Order date",
    "needed_date": "Date needed",
    "self_pay": "Self pay",
    "prescriber_name": "Ordered by",
    "prescriber_npi": "Ordering NPI",
    "external_id": "Id in your system",
    "assignee_id": "Assigned to",
    "owner_id": "Owner",
    "warehouse_id": "Warehouse",
    "approval": "Approval",
    "approval_note": "Approval note",
    "purpose": "For",
    "items": "Items",
    "medical": "Medical part",
    "deleted_at": "Deleted",
    "delete_reason": "Delete reason",
    "details": "Order details",
}
"""The fields whose changes are kept, and their names. Others (times, who changed it) are
the change line itself. "details" is the order's working details (`domain/details.py`):
its line names the fields that changed, never their values."""


def _value(order: Order, name: str) -> str:
    if name == "items":
        return "; ".join(
            f"{i.code} x{i.quantity}"
            + (f" at {i.charge_cents / 100:.2f}" if i.charge_cents is not None else "")
            + (f" {i.price_type}" if i.price_type else "")
            + (f" ({', '.join(i.modifiers)})" if i.modifiers else "")
            for i in order.items
        )
    value = getattr(order, name)
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def changes_between(
    before: Order, after: Order, *, at: datetime, new_id: Callable[[], UUID]
) -> list[FieldChange]:
    """One line per kept field that differs. The medical part says only that it changed.
    `new_id` makes each line's id."""
    made: list[FieldChange] = []
    make = new_id
    for name in FIELD_LABEL:
        if name == "details":
            continue
        if name == "medical":
            if before.medical != after.medical:
                made.append(
                    FieldChange(
                        make(),
                        after.tenant_id,
                        after.id,
                        at,
                        name,
                        "",
                        "changed",
                        by_user=after.updated_by,
                    )
                )
            continue
        old, new = _value(before, name), _value(after, name)
        if old != new:
            made.append(
                FieldChange(
                    make(), after.tenant_id, after.id, at, name, old, new, by_user=after.updated_by
                )
            )
    return made


# ---- calls -------------------------------------------------------------------------------

CallDirection = Literal["in", "out"]
DIRECTIONS: tuple[CallDirection, ...] = get_args(CallDirection)


@dataclass(frozen=True, slots=True)
class Call:
    id: UUID
    tenant_id: UUID
    order_id: UUID
    user_id: UUID
    started_at: datetime
    ended_at: datetime | None = None
    seconds: int | None = None
    direction: CallDirection = "out"
    note: str = ""

    @property
    def running(self) -> bool:
        return self.ended_at is None


def stopped(call: Call, at: datetime, note: str = "") -> Call:
    """The call ended now, with its length in whole seconds, at most 12 hours."""
    if call.ended_at is not None:
        raise ConflictError("that call has already ended")
    end = min(max(at, call.started_at), call.started_at + MAX_CALL)
    text = " ".join(note.split()) or call.note
    if len(text) > MAX_CALL_NOTE:
        raise ValidationError(f"a call's note can be at most {MAX_CALL_NOTE} characters")
    return Call(
        id=call.id,
        tenant_id=call.tenant_id,
        order_id=call.order_id,
        user_id=call.user_id,
        started_at=call.started_at,
        ended_at=end,
        seconds=int((end - call.started_at).total_seconds()),
        direction=call.direction,
        note=text,
    )


def direction_of(value: str) -> CallDirection:
    for direction in DIRECTIONS:
        if direction == value:
            return direction
    raise ValidationError("a call is in or out")


def total_seconds(calls: Sequence[Call]) -> int:
    return sum(c.seconds or 0 for c in calls)


# ---- confirmations -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Confirmation:
    id: UUID
    tenant_id: UUID
    order_id: UUID
    kind: str
    channel: str
    status: str
    sent_at: datetime
    message_id: UUID | None = None
    problem: str = ""
    sent_by: UUID | None = None


# ---- note rules --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class NoteRule:
    """On an order of `order_type` (empty: every type without its own rules), notes of
    `note_type` may be written, with one of `reasons` (empty: any reason)."""

    tenant_id: UUID
    order_type: str
    note_type: str
    reasons: tuple[str, ...] = ()
    reason_required: bool = False
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def rules_for(order_type: str, rules: Sequence[NoteRule]) -> tuple[NoteRule, ...]:
    """The rules that apply to an order of the type: its own, else those for every type."""
    own = tuple(r for r in rules if r.order_type == order_type and order_type)
    return own or tuple(r for r in rules if not r.order_type)


def check_note(order_type: str, rules: Sequence[NoteRule], kind: str, reason: str) -> None:
    """Refuse a note type or reason the order's type does not allow."""
    applying = rules_for(order_type, rules)
    if not applying:
        return
    rule = next((r for r in applying if r.note_type == kind), None)
    if rule is None:
        allowed = ", ".join(r.note_type for r in applying)
        raise ValidationError(f"on this order type a note is one of: {allowed}")
    if rule.reason_required and not reason:
        raise ValidationError("this kind of note needs a reason")
    if reason and rule.reasons and reason not in rule.reasons:
        raise ValidationError(
            f"choose a reason this kind of note allows: {', '.join(rule.reasons)}"
        )


def clean_note_rules(
    tenant_id: UUID,
    order_type: str,
    rows: Sequence[tuple[str, Sequence[str], bool]],
    *,
    at: datetime,
    by: UUID,
) -> list[NoteRule]:
    seen: set[str] = set()
    made: list[NoteRule] = []
    for note_type, reasons, required in rows:
        kind = note_type.strip()
        if not kind:
            raise ValidationError("each rule names a note type")
        if kind in seen:
            raise ValidationError(f"note type {kind} is given twice")
        seen.add(kind)
        made.append(
            NoteRule(
                tenant_id,
                order_type.strip(),
                kind,
                tuple(dict.fromkeys(r.strip() for r in reasons if r.strip())),
                required,
                at,
                by,
            )
        )
    return made


# ---- custom fields -----------------------------------------------------------------------

FieldKind = Literal["text", "number", "date", "yes_no", "choice"]
FIELD_KINDS: tuple[FieldKind, ...] = get_args(FieldKind)
KIND_LABEL: dict[FieldKind, str] = {
    "text": "Text",
    "number": "Number",
    "date": "Date",
    "yes_no": "Yes or no",
    "choice": "One of a list",
}


@dataclass(frozen=True, slots=True)
class CustomField:
    id: UUID
    tenant_id: UUID
    key: str
    label: str
    kind: FieldKind
    created_at: datetime
    updated_at: datetime
    choices: tuple[str, ...] = ()
    order_type: str = ""
    """Empty: on every order. Else only on orders of this type."""
    required: bool = False
    position: int = 0
    active: bool = True
    updated_by: UUID | None = None

    def applies(self, order_type: str) -> bool:
        return self.active and (not self.order_type or self.order_type == order_type)


def kind_of(value: str) -> FieldKind:
    for kind in FIELD_KINDS:
        if kind == value:
            return kind
    raise ValidationError("a field is text, a number, a date, yes or no, or a choice")


def clean_key(value: str) -> str:
    key = value.strip().lower()
    if not _KEY.match(key):
        raise ValidationError(
            "a field's key starts with a letter and has only small letters, digits and _"
        )
    return key


def clean_choices(kind: FieldKind, choices: Sequence[str]) -> tuple[str, ...]:
    found = tuple(dict.fromkeys(" ".join(c.split()) for c in choices if c.strip()))
    if kind != "choice":
        return ()
    if not found:
        raise ValidationError("a choice field needs its choices")
    if len(found) > MAX_CHOICES:
        raise ValidationError(f"a field can have at most {MAX_CHOICES} choices")
    return found


def clean_value(field_def: CustomField, value: str) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        return ""
    if len(text) > MAX_VALUE:
        raise ValidationError(f"{field_def.label} can be at most {MAX_VALUE} characters")
    if field_def.kind == "number":
        try:
            float(text)
        except ValueError:
            raise ValidationError(f"{field_def.label} is a number") from None
    elif field_def.kind == "date":
        try:
            text = date.fromisoformat(text).isoformat()
        except ValueError:
            raise ValidationError(f"{field_def.label} is a date") from None
    elif field_def.kind == "yes_no":
        if text.lower() not in ("yes", "no"):
            raise ValidationError(f"{field_def.label} is yes or no")
        text = text.capitalize()
    elif field_def.kind == "choice" and text not in field_def.choices:
        raise ValidationError(f"choose {field_def.label} from its list")
    return text


def missing_required(
    order: Order, defs: Sequence[CustomField], values: Mapping[str, str]
) -> tuple[str, ...]:
    return tuple(
        d.label
        for d in defs
        if d.required and d.applies(order.order_type) and not values.get(d.key, "")
    )


# ---- settings ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DeskSettings:
    start_claim_on_completion: bool = True
    """Completing an order asks billing for its charges and draft claims."""
    price_new_lines: bool = True
    """A line added without a charge takes the fee schedule's price."""
    system_notes: bool = True
    """Cancelling, deleting and completing write a note on the order."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None


# ---- delete and duplicates -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DraftFacts:
    """What a delete asks about the order besides the order itself."""

    documents: int = 0
    papers: int = 0
    forms: int = 0
    stock_held: int = 0
    claims: int = 0


def delete_refusal(order: Order, facts: DraftFacts) -> str:
    """Why the order is not a draft that may be deleted, or "" when it is."""
    if order.deleted_at is not None:
        return "the order is already deleted"
    if order.source != "person":
        return "only an order a person made is deleted; cancel this one instead"
    if order.status not in OPEN_STATUSES:
        return "only an open or on-hold order is deleted; this one is cancelled or completed"
    named = [
        (len(order.items), "items"),
        (facts.documents, "documents"),
        (facts.papers, "paperwork"),
        (facts.forms, "printed forms"),
        (facts.stock_held, "stock held"),
        (facts.claims, "claims"),
    ]
    found = [what for count, what in named if count]
    if found:
        return f"the order has {', '.join(found)}: cancel it instead"
    return ""


def clean_delete_reason(value: str) -> str:
    reason = " ".join(value.split())
    if not reason:
        raise ValidationError("say why the order is deleted")
    if len(reason) > MAX_DELETE_REASON:
        raise ValidationError(f"the reason can be at most {MAX_DELETE_REASON} characters")
    return reason


def duplicates(
    order_type: str, others: Sequence[Order], *, leave_out: UUID | None = None
) -> list[Order]:
    """The contact's orders of the same type still open or on hold, not deleted."""
    if not order_type:
        return []
    return [
        o
        for o in others
        if o.order_type == order_type
        and o.status in OPEN_STATUSES
        and o.deleted_at is None
        and o.id != leave_out
    ]


# ---- bulk field changes ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BulkFields:
    """What a bulk change sets on every order chosen. A field left `keep` is unchanged;
    a None value clears it."""

    assignee_id: UUID | None = None
    owner_id: UUID | None = None
    warehouse_id: UUID | None = None
    branch_id: UUID | None = None
    needed_date: str = ""
    set_fields: frozenset[str] = field(default_factory=frozenset[str])
    """The names of the fields above to set."""

    def chosen(self) -> frozenset[str]:
        known = {f.name for f in fields(self)} - {"set_fields"}
        return frozenset(n for n in self.set_fields if n in known)
