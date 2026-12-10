"""The paperwork an order needs before it can move on: one row per paper, for the order or
for one of its items, its state with history, and the rules that make it valid.

The generic part holds no medical field. A paper's kind is a code of the `paperwork_kind`
list, which orders owns and a client may edit (a prescription, a certificate of medical
necessity, a written order, a face-to-face note, a delivery ticket, other). What a paper
says (its diagnoses, the answers on it) is sealed in the order's medical part, behind
`orders.medical.*`.

A paper moves needed -> requested (asked again up to a limit) -> received (a document of
the `documents` module) -> valid (signed, with its dates) -> expired. A rejected paper goes
back to needed, with the reason kept. A recertification is a new row that replaces the old
one; the old one stays as history. The rules:

- A paper is valid only when it is received, signed, and today is inside its validity.
- A paper with a length of need is valid from its start (the signed date unless another is
  given) until start + length; a length of 99 months is for life.
- The signed date may not be in the future, nor before the order date less the client's
  window (90 days unless the client sets another).
- A paper that expires within 30 days raises a warning and a "Needs you" item, once.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Literal, cast, get_args
from uuid import UUID

from connect.platform.common.errors import ConflictError, ValidationError

PaperState = Literal["needed", "requested", "received", "valid", "expired"]
PAPER_STATES: tuple[PaperState, ...] = get_args(PaperState)
PAPER_STATE_LABEL: dict[PaperState, str] = {
    "needed": "Needed",
    "requested": "Requested",
    "received": "Received",
    "valid": "Signed and valid",
    "expired": "Expired",
}

Purpose = Literal["initial", "recertification", "revision"]
PURPOSES: tuple[Purpose, ...] = get_args(Purpose)

RequestedHow = Literal["fax", "portal", "hand"]
REQUESTED_HOW: tuple[RequestedHow, ...] = get_args(RequestedHow)

PaperSource = Literal["person", "intake", "orders", "legacy"]
"""Who added the paper: a person, the Intake employee, the order's own settings (a needed
paper made by `sync`), or a loader of the existing product's records."""

PaperAction = Literal[
    "added",
    "requested",
    "reasked",
    "received",
    "signed",
    "rejected",
    "expired",
    "recertified",
    "replaced",
    "warned",
]
PAPER_ACTIONS: tuple[PaperAction, ...] = get_args(PaperAction)

MOVES: dict[PaperState, frozenset[PaperState]] = {
    "needed": frozenset({"requested", "received"}),
    "requested": frozenset({"requested", "received"}),
    "received": frozenset({"valid", "expired", "needed"}),
    "valid": frozenset({"expired", "needed"}),
    "expired": frozenset(),
}
"""The only moves there are. Requested to requested is asking again; to needed is a
rejection. An expired paper is replaced by a recertification, never moved again."""

LIFETIME = 99
"""A length of need of 99 months is for life: the paper does not expire."""
MAX_LENGTH_OF_NEED = 99
LENGTH_OF_NEED_KINDS: frozenset[str] = frozenset({"RX", "CMN", "DWO"})
"""The kinds that may carry a length of need: a prescription, a certificate of medical
necessity and a written order."""

EXPIRY_WARNING_DAYS = 30
DEFAULT_SIGNED_WINDOW_DAYS = 90
DEFAULT_REASK_LIMIT = 2
DEFAULT_REASK_DAYS = 3
"""As Intake's doctor reminders: two reminders, three days apart."""
MAX_REASON = 500
MAX_KINDS = 20
MAX_ANSWERS = 50

_KIND = re.compile(r"^[A-Z0-9][A-Z0-9_]{0,19}$")


@dataclass(frozen=True, slots=True)
class Paper:
    id: UUID
    tenant_id: UUID
    order_id: UUID
    kind: str
    """A code of the `paperwork_kind` list."""
    state: PaperState
    created_at: datetime
    updated_at: datetime
    item_id: UUID | None = None
    """The order item the paper is for, or None for the whole order."""
    purpose: Purpose = "initial"
    requested_from: UUID | None = None
    """The person asked, kept by `directory` (no key)."""
    requested_how: RequestedHow | None = None
    requested_at: datetime | None = None
    reask_count: int = 0
    next_reask_on: date | None = None
    document_id: UUID | None = None
    """The document received, kept by `documents` (no key)."""
    received_at: datetime | None = None
    signed_on: date | None = None
    valid_from: date | None = None
    valid_until: date | None = None
    """The last day the paper is valid. None: no end."""
    length_of_need_months: int | None = None
    replaces_id: UUID | None = None
    replaced_by_id: UUID | None = None
    rejected_reason: str = ""
    """Why it was last rejected. Kept when the paper is asked for again."""
    warned_on: date | None = None
    """When its coming expiry was raised. A warning is raised once."""
    created_by: UUID | None = None
    updated_by: UUID | None = None
    source: PaperSource = "person"
    legacy_id: str | None = None
    """The paper's id in the existing product, for loading it later. Never shown in a
    browser."""

    @property
    def replaced(self) -> bool:
        return self.replaced_by_id is not None

    @property
    def key(self) -> tuple[str, UUID | None]:
        return self.kind, self.item_id

    def valid_on(self, day: date) -> bool:
        """Received, signed, and the day inside its validity."""
        return (
            self.state == "valid"
            and self.document_id is not None
            and self.signed_on is not None
            and self.valid_from is not None
            and self.valid_from <= day
            and (self.valid_until is None or day <= self.valid_until)
        )

    def state_on(self, day: date) -> PaperState:
        """The state as of that day: a valid paper past its last day is expired."""
        if self.state == "valid" and self.valid_until is not None and day > self.valid_until:
            return "expired"
        return self.state

    def expiring_on(self, day: date, within: int = EXPIRY_WARNING_DAYS) -> bool:
        """Valid today and its last day within `within` days, not yet replaced."""
        return (
            not self.replaced
            and self.valid_on(day)
            and self.valid_until is not None
            and (self.valid_until - day).days <= within
        )


@dataclass(frozen=True, slots=True)
class PaperMove:
    """One line of a paper's history. Only ever added."""

    id: UUID
    tenant_id: UUID
    order_id: UUID
    paper_id: UUID
    action: PaperAction
    from_state: PaperState | None
    to_state: PaperState
    at: datetime
    by_user: UUID | None = None
    by_module: str = ""
    note: str = ""


@dataclass(frozen=True, slots=True)
class Need:
    """One paper the order needs, as the settings decide."""

    kind: str
    item_id: UUID | None = None
    item_code: str = ""
    """The item's code, when the paper is for one item."""
    origin: Literal["type", "item", "payer"] = "type"

    @property
    def key(self) -> tuple[str, UUID | None]:
        return self.kind, self.item_id

    @property
    def label(self) -> str:
        return f"{self.kind} for {self.item_code}" if self.item_code else self.kind


@dataclass(frozen=True, slots=True)
class PaperworkSettings:
    """Which papers an order needs, per order type and per item code, and the client's
    windows."""

    tenant_id: UUID
    by_type: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    by_item: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    signed_window_days: int = DEFAULT_SIGNED_WINDOW_DAYS
    reask_limit: int = DEFAULT_REASK_LIMIT
    reask_days: int = DEFAULT_REASK_DAYS
    updated_at: datetime | None = None
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class PayerPaperwork:
    """A payer's own paperwork, from a rule set of the kind `paperwork_required`. Each part
    it names replaces the settings' for that part; a part it leaves out keeps them."""

    order_kinds: tuple[str, ...] | None = None
    item_kinds: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])


@dataclass(frozen=True, slots=True)
class PaperMedical:
    """What a paper says, sealed in the order's medical part."""

    diagnoses: tuple[str, ...] = ()
    answers: Mapping[str, str] = field(default_factory=dict[str, str])


def paper_state_of(value: object) -> PaperState:
    for state in PAPER_STATES:
        if state == value:
            return state
    raise ValidationError(f"{value} is not a paperwork state")


def purpose_of(value: object) -> Purpose:
    for purpose in PURPOSES:
        if purpose == value:
            return purpose
    raise ValidationError(f"{value} is not a purpose: use initial, recertification or revision")


def requested_how_of(value: object) -> RequestedHow:
    for how in REQUESTED_HOW:
        if how == value:
            return how
    raise ValidationError(f"{value} is not a way to ask: use fax, portal or hand")


def action_of(value: object) -> PaperAction:
    for action in PAPER_ACTIONS:
        if action == value:
            return action
    return "added"


def check_move(current: PaperState, to: PaperState) -> None:
    if to not in MOVES[current]:
        raise ConflictError(
            f"a paper that is {PAPER_STATE_LABEL[current].lower()} cannot be made "
            f"{PAPER_STATE_LABEL[to].lower()}"
        )


def clean_kind(value: object) -> str:
    code = "".join(str(value or "").split()).upper()
    if not _KIND.match(code):
        raise ValidationError(f"{code[:24] or 'an empty value'} is not a paperwork kind")
    return code


def clean_kinds(values: Sequence[object]) -> tuple[str, ...]:
    found = tuple(dict.fromkeys(clean_kind(value) for value in values))
    if len(found) > MAX_KINDS:
        raise ValidationError(f"name at most {MAX_KINDS} paperwork kinds")
    return found


def clean_reason(value: str) -> str:
    text = " ".join(value.split())
    if not text:
        raise ValidationError("say why the paper is rejected")
    if len(text) > MAX_REASON:
        raise ValidationError(f"the reason can be at most {MAX_REASON} characters")
    return text


def check_windows(signed_window_days: int, reask_limit: int, reask_days: int) -> None:
    if not 0 <= signed_window_days <= 3650:
        raise ValidationError("the signed-date window must be between 0 and 3650 days")
    # As Intake's doctor reminders.
    if not 0 <= reask_limit <= 10:
        raise ValidationError("the times a paper is asked for again must be between 0 and 10")
    if not 1 <= reask_days <= 30:
        raise ValidationError("the days between asking again must be between 1 and 30")


def add_months(day: date, months: int) -> date:
    """The same day `months` later, or the month's last day when it has no such day."""
    total = day.month - 1 + months
    year, month = day.year + total // 12, total % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def check_signed(signed_on: date, today: date, order_day: date, window_days: int) -> date:
    """Not in the future, and not before the order date less the client's window."""
    if signed_on > today:
        raise ValidationError("the signed date cannot be in the future")
    earliest = order_day - timedelta(days=window_days)
    if signed_on < earliest:
        raise ValidationError(
            f"the signed date is more than {window_days} days before the order date"
        )
    return signed_on


def validity(
    kind: str,
    signed_on: date,
    *,
    valid_from: date | None,
    valid_until: date | None,
    length_of_need: int | None,
) -> tuple[date, date | None, int | None]:
    """From when to when the paper is valid. A length of need sets the end (start + length;
    99 is for life); else the end given, else none."""
    start = valid_from or signed_on
    if length_of_need is not None:
        if kind not in LENGTH_OF_NEED_KINDS:
            raise ValidationError(f"a {kind} has no length of need")
        if not 1 <= length_of_need <= MAX_LENGTH_OF_NEED:
            raise ValidationError(f"the length of need is 1 to {MAX_LENGTH_OF_NEED} months")
        if valid_until is not None:
            raise ValidationError("give a length of need or a last valid day, not both")
        end = None if length_of_need == LIFETIME else add_months(start, length_of_need)
        return start, end, length_of_need
    if valid_until is not None and valid_until < start:
        raise ValidationError("the last valid day is before the paper starts")
    return start, valid_until, None


def required(
    order_type: str,
    items: Sequence[tuple[UUID, str]],
    settings: PaperworkSettings,
    payer: PayerPaperwork | None = None,
) -> tuple[Need, ...]:
    """The papers an order needs: those of its type, for the whole order, and those of each
    item's code, for that item. A payer's own paperwork replaces each part it names."""
    found: dict[tuple[str, UUID | None], Need] = {}
    if payer is not None and payer.order_kinds is not None:
        for kind in payer.order_kinds:
            found.setdefault((kind, None), Need(kind, origin="payer"))
    else:
        for kind in settings.by_type.get(order_type, ()):
            found.setdefault((kind, None), Need(kind, origin="type"))
    for item_id, code in items:
        if payer is not None and code in payer.item_kinds:
            kinds, origin = payer.item_kinds[code], "payer"
        else:
            kinds, origin = settings.by_item.get(code, ()), "item"
        for kind in kinds:
            found.setdefault(
                (kind, item_id),
                Need(kind, item_id, code, "payer" if origin == "payer" else "item"),
            )
    return tuple(found.values())


def current(papers: Sequence[Paper], need: Need) -> Paper | None:
    """The paper on file for a need: the one not replaced."""
    return next((p for p in papers if p.key == need.key and not p.replaced), None)


def satisfied(papers: Sequence[Paper], need: Need, day: date) -> bool:
    """A paper of the need is valid on the day, a replaced one included while it lasts."""
    return any(p.key == need.key and p.valid_on(day) for p in papers)


PAYER_PAPERWORK = "paperwork_required"
"""The kind of rule set, owned by orders, that sets a payer's own paperwork."""
PAYER_PAPERWORK_SCOPE = ("payer_id", "order_type")

PAYER_PAPERWORK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "order_kinds": {"type": "array", "items": {"type": "string"}},
        "item_kinds": {
            "type": "object",
            "additionalProperties": {"type": "array", "items": {"type": "string"}},
        },
    },
}


def _kinds_list(value: object, what: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValidationError(f"list the paperwork kinds for {what}")
    return clean_kinds(cast(list[Any], value))


def clean_payer_paperwork(body: Mapping[str, Any]) -> dict[str, Any]:
    """The body of a `paperwork_required` rule set, cleaned: the kinds for the whole order
    and per item code, each part optional, at least one named."""
    cleaned: dict[str, Any] = {}
    if body.get("order_kinds") is not None:
        cleaned["order_kinds"] = list(_kinds_list(body["order_kinds"], "the order"))
    items = body.get("item_kinds")
    if items is not None:
        if not isinstance(items, dict):
            raise ValidationError("give the item kinds per item code")
        by_code: dict[str, list[str]] = {}
        for code, kinds in cast(dict[str, Any], items).items():
            key = "".join(str(code).split()).upper()
            if not key or len(key) > 20:
                raise ValidationError(f"{code} is not an item code")
            by_code[key] = list(_kinds_list(kinds, key))
        cleaned["item_kinds"] = by_code
    if not cleaned:
        raise ValidationError("name the paperwork for the order, for item codes, or both")
    return cleaned


def payer_paperwork(body: Mapping[str, Any]) -> PayerPaperwork:
    cleaned = clean_payer_paperwork(body)
    order = cleaned.get("order_kinds")
    items = cast(dict[str, list[str]], cleaned.get("item_kinds") or {})
    return PayerPaperwork(
        order_kinds=tuple(order) if order is not None else None,
        item_kinds={code: tuple(kinds) for code, kinds in items.items()},
    )


def clean_answers(values: Mapping[str, object]) -> dict[str, str]:
    if len(values) > MAX_ANSWERS:
        raise ValidationError(f"a paper keeps at most {MAX_ANSWERS} answers")
    found: dict[str, str] = {}
    for question, answer in values.items():
        key = " ".join(str(question).split())[:80]
        if not key:
            raise ValidationError("each answer needs its question")
        found[key] = " ".join(str(answer or "").split())[:500]
    return found
