"""Payer and plan master data beside the payer and plan records (t_0107).

- **History.** Each change of a payer, plan, administrator, network or source id is kept as a
  line: which fields changed, their values before and after, who and when. Only added to.
  Business data only; a payer record holds no patient data.
- **Administrators and networks** are records of their own (`PlanParty`). A plan may name one
  of each by id; its text fields stay as they were written.
- **Source ids.** The id another system (the existing product, a clearinghouse, an
  eligibility provider, a loaded file) knows a payer, plan, administrator or network by. One
  id of one system names one record of a kind.
- **Typed fees.** The money and percent details of a payer are kept as written; their typed
  values are read beside them, and a value that is not a number is a warning, never a refusal.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

EntityKind = Literal["payer", "plan", "administrator", "network", "source_id"]
HistoryAction = Literal[
    "added", "changed", "deactivated", "reactivated", "ended", "list_saved", "removed"
]
PartyKind = Literal["administrator", "network"]
PARTY_KINDS: tuple[PartyKind, ...] = get_args(PartyKind)
PARTY_KIND_LABEL: dict[PartyKind, str] = {
    "administrator": "Plan administrator",
    "network": "Provider network",
}
MappedKind = Literal["payer", "plan", "administrator", "network"]
MAPPED_KINDS: tuple[MappedKind, ...] = get_args(MappedKind)

MAX_VALUE = 500
MAX_NOTE = 1000


# ---- history ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FieldChange:
    field: str
    before: str
    after: str


@dataclass(frozen=True, slots=True)
class HistoryLine:
    id: UUID
    tenant_id: UUID
    entity_kind: EntityKind
    entity_key: str
    at: datetime
    by: UUID | None
    action: HistoryAction
    changes: tuple[FieldChange, ...] = ()
    note: str = ""


def _shown(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, str | int | float | Decimal | UUID | date):
        text = str(value)
    else:
        text = json.dumps(value, sort_keys=True, default=str, ensure_ascii=False)
    return text[:MAX_VALUE]


def field_changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> tuple[FieldChange, ...]:
    """The fields whose value differs, by name, each value as text (at most 500 characters).
    A field only one side has counts as changed from or to nothing."""
    found: list[FieldChange] = []
    for key in sorted(set(before) | set(after)):
        old, new = before.get(key), after.get(key)
        if _shown(old) != _shown(new):
            found.append(FieldChange(key, _shown(old), _shown(new)))
    return tuple(found)


def clean_note(value: str) -> str:
    text = " ".join(value.split())
    if len(text) > MAX_NOTE:
        raise ValidationError(f"a note is at most {MAX_NOTE} characters")
    return text


def check_end_date(end_date: date | None, *, starts: date | None = None) -> date | None:
    if end_date is not None and starts is not None and end_date < starts:
        raise ValidationError("the end date is before the record was added")
    return end_date


# ---- administrators and networks ----------------------------------------------------------

_URL = re.compile(r"^https?://[^\s/]+\.[^\s]+$", re.I)
_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._\-/]*$")


@dataclass(frozen=True, slots=True)
class PlanParty:
    """A plan administrator (such as a third-party administrator) or a provider network."""

    id: UUID
    tenant_id: UUID
    kind: PartyKind
    name: str
    created_at: datetime
    updated_at: datetime
    code: str = ""
    phone: str = ""
    website: str = ""
    notes: str = ""
    active: bool = True
    source: Literal["person", "legacy"] = "person"
    created_by: UUID | None = None
    updated_by: UUID | None = None


def party_kind_of(value: object) -> PartyKind:
    for kind in PARTY_KINDS:
        if kind == value:
            return kind
    raise ValidationError("a kind is administrator or network")


def clean_party(party: PlanParty) -> PlanParty:
    name = " ".join(party.name.split())
    if not name or len(name) > 200:
        raise ValidationError("give a name of at most 200 characters")
    code = " ".join(party.code.split()).upper()
    if code and (len(code) > 45 or not _CODE.match(code)):
        raise ValidationError("a code is up to 45 letters, digits and . _ - /")
    phone = re.sub(r"\D", "", party.phone)
    if len(phone) == 11 and phone.startswith("1"):
        phone = phone[1:]
    if party.phone.strip() and len(phone) != 10:
        raise ValidationError("the phone needs a 10-digit number")
    website = party.website.strip()
    if website and (len(website) > 300 or not _URL.match(website)):
        raise ValidationError("a website starts with https:// or http://")
    return replace(
        party,
        kind=party_kind_of(party.kind),
        name=name,
        code=code,
        phone=phone,
        website=website,
        notes=party.notes.strip()[:MAX_NOTE],
    )


def party_values(party: PlanParty) -> dict[str, Any]:
    return {
        "name": party.name,
        "code": party.code,
        "phone": party.phone,
        "website": party.website,
        "notes": party.notes,
        "active": party.active,
    }


# ---- source ids ---------------------------------------------------------------------------

_SYSTEM = re.compile(r"^[a-z][a-z0-9_.-]{0,39}$")


@dataclass(frozen=True, slots=True)
class SourceId:
    """The id another system knows a record by."""

    id: UUID
    tenant_id: UUID
    entity_kind: MappedKind
    entity_key: str
    """The payer's id, or the plan's, administrator's or network's UUID as text."""
    system: str
    """Which system: `legacy`, `availity`, `change_healthcare`, `fee_file`, ..."""
    source_id: str
    created_at: datetime
    updated_at: datetime
    note: str = ""
    active: bool = True
    created_by: UUID | None = None
    updated_by: UUID | None = None


def mapped_kind_of(value: object) -> MappedKind:
    for kind in MAPPED_KINDS:
        if kind == value:
            return kind
    raise ValidationError("a source id names a payer, plan, administrator or network")


def clean_system(value: str) -> str:
    text = value.strip().lower().replace(" ", "_")
    if not _SYSTEM.match(text):
        raise ValidationError(
            "name the system in lower case letters, digits, _ . or -, such as legacy or availity"
        )
    return text


def clean_source_id(item: SourceId) -> SourceId:
    source_id = item.source_id.strip()
    if not source_id or len(source_id) > 120:
        raise ValidationError("give the other system's id, at most 120 characters")
    key = item.entity_key.strip()
    if not key or len(key) > 80:
        raise ValidationError("name the record the id belongs to")
    return replace(
        item,
        entity_kind=mapped_kind_of(item.entity_kind),
        entity_key=key,
        system=clean_system(item.system),
        source_id=source_id,
        note=" ".join(item.note.split())[:MAX_VALUE],
    )


def taken_by_other(item: SourceId, others: Sequence[SourceId]) -> SourceId | None:
    """An active id of the same system and kind already naming another record."""
    for other in others:
        if (
            other.active
            and other.id != item.id
            and other.entity_kind == item.entity_kind
            and other.system == item.system
            and other.source_id == item.source_id
        ):
            return other
    return None


# ---- typed money and percent details ------------------------------------------------------

MoneyOrPercent = Literal["money", "percent"]
TYPED_DETAILS: dict[str, MoneyOrPercent] = {
    "percentage": "percent",
    "admin_fee_percent": "percent",
    "admin_fee_flat": "money",
    "penalty_percent": "percent",
    "penalty_flat": "money",
}
"""The payer details that are an amount or a percentage, though kept as written."""

_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")


@dataclass(frozen=True, slots=True)
class TypedDetail:
    key: str
    kind: MoneyOrPercent
    written: str
    value: Decimal | None
    """The amount in dollars, or the percentage (12.5 for 12.5%). None when not a number."""
    warning: str = ""


def read_typed(key: str, kind: MoneyOrPercent, written: str) -> TypedDetail:
    """`$1,250.00`, `1250`, `12.5%`, `12.5` read as numbers. Something else is kept as written
    with a warning; nothing is refused."""
    text = written.strip().replace(",", "").replace(" ", "")
    money = kind == "money"
    text = text.removeprefix("$").removeprefix("USD") if money else text.removesuffix("%")
    if not _NUMBER.match(text):
        return TypedDetail(key, kind, written, None, f"{key} is not a number: kept as written")
    try:
        value = Decimal(text)
    except InvalidOperation:  # pragma: no cover - the pattern already refused it
        return TypedDetail(key, kind, written, None, f"{key} is not a number: kept as written")
    if value < 0:
        return TypedDetail(key, kind, written, value, f"{key} is below zero")
    if kind == "percent" and value > 100:
        return TypedDetail(key, kind, written, value, f"{key} is more than 100%")
    places = 2 if kind == "money" else 4
    if value.as_tuple().exponent < -places:  # type: ignore[operator]
        return TypedDetail(
            key, kind, written, value, f"{key} has more than {places} decimal places"
        )
    return TypedDetail(key, kind, written, value)


def typed_details(details: Mapping[str, Any]) -> tuple[TypedDetail, ...]:
    """The typed reading of each money or percent detail the payer has."""
    return tuple(
        read_typed(key, kind, str(details[key]))
        for key, kind in TYPED_DETAILS.items()
        if str(details.get(key) or "").strip()
    )


# ---- the payer directory ------------------------------------------------------------------

DIRECTORY_DETAILS: tuple[str, ...] = (
    "portal_type",
    "portal_email",
    "portal_claims",
    "verification_url",
    "portal_comment",
    "remit_url",
    "remit_type",
    "transmission_type",
    "submission",
    "submission_type",
    "enrollment",
    "enrollment_required",
)
"""The payer details a portal and integration directory shows."""
DIRECTORY_EDI: tuple[str, ...] = ("edi_837p", "edi_837i", "edi_835", "edi_276")
