"""The client's own order system (EMR or DME system): which of its optional operations a
client switched on, how our fields are named there, the ids it gave our records, and what
was done (GF16).

Every connector enters an order and reads it back (`DmeSystem`). The optional operations
(a patient on their own, a file on its own, an order's status) are each switched on by the
client, all off by default, and only when the connector offers them. An operation that is
off or not offered is never attempted: the work becomes a task for a person, and the
history says why.

The field map is data: which of our neutral fields goes to which field name of the system,
and how it is written. No vendor's field names are known here; a client's map is entered
once the system's own fields are known.

Nothing here holds patient data. An operation's history names the record by id, the
operation, who asked, when, what came back (the system's ids) and a short reason in our
own words.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

Operation = Literal[
    "orders.enter",
    "orders.read",
    "patients.search",
    "patients.create",
    "patients.update",
    "documents.to_patient",
    "documents.to_order",
    "orders.status",
]
OPERATIONS: tuple[Operation, ...] = get_args(Operation)
BASE_OPERATIONS: frozenset[Operation] = frozenset({"orders.enter", "orders.read"})
OPTIONAL_OPERATIONS: tuple[Operation, ...] = tuple(
    op for op in OPERATIONS if op not in BASE_OPERATIONS
)
OPERATION_LABELS: dict[Operation, str] = {
    "orders.enter": "Enter a finished order",
    "orders.read": "Read an order back",
    "patients.search": "Find a patient",
    "patients.create": "Add a patient",
    "patients.update": "Change a patient's details",
    "documents.to_patient": "File a document on a patient",
    "documents.to_order": "File a document on an order",
    "orders.status": "Read an order's status",
}

OperationState = Literal[
    "pending", "done", "not_supported", "not_enabled", "needs_person", "failed"
]
OPERATION_STATES: tuple[OperationState, ...] = get_args(OperationState)
"""`pending`: asked, no answer kept yet (after a crash it is the record a retry reconciles);
`done`; `not_supported`: the system does not offer it; `not_enabled`: the client has it off;
`needs_person`: the system answered with something only a person can decide (a partial
match, several patients, a field the map needs); `failed`: the system did not do it, a
retry with the same key may."""
TO_PERSON: frozenset[OperationState] = frozenset({"not_supported", "not_enabled", "needs_person"})

LinkKind = Literal["patient", "order", "document"]
LINK_KINDS: tuple[LinkKind, ...] = get_args(LinkKind)

MAX_KEY = 200
MAX_PROBLEM = 300
MAX_RULES = 60
_KEY = re.compile(r"^[A-Za-z0-9:._/-]{1,200}$")
_RECORD_TYPE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_TARGET = re.compile(r"^[A-Za-z][A-Za-z0-9_.\-\[\]]{0,79}$")


def operation_of(value: object) -> Operation:
    for option in OPERATIONS:
        if option == value:
            return option
    raise ValidationError(f"{str(value)[:40]} is not an operation of an order system")


def clean_enabled(values: Sequence[str], offered: frozenset[str]) -> tuple[Operation, ...]:
    """The optional operations a client switches on. Only what the system offers may be on;
    the base operations are not switched here."""
    chosen: list[Operation] = []
    for value in values:
        op = operation_of(value)
        if op in BASE_OPERATIONS:
            raise ValidationError(f"{OPERATION_LABELS[op]} is part of every order system")
        if op not in offered:
            raise ValidationError(f"{OPERATION_LABELS[op]} is not supported by this system")
        if op not in chosen:
            chosen.append(op)
    return tuple(op for op in OPTIONAL_OPERATIONS if op in chosen)


def clean_key(value: str) -> str:
    text = value.strip()
    if not _KEY.match(text):
        raise ValidationError(f"an idempotency key is 1 to {MAX_KEY} letters, digits and : . _ / -")
    return text


def clean_record_type(value: str) -> str:
    if not _RECORD_TYPE.match(value):
        raise ValidationError("a record type is lower case letters, digits and _")
    return value


def clean_problem(value: str) -> str:
    text = " ".join(value.split())
    return text[: MAX_PROBLEM - 1] + "…" if len(text) > MAX_PROBLEM else text


# ---- field map ---------------------------------------------------------------------------

SOURCE_FIELDS: tuple[str, ...] = (
    "patient.first_name",
    "patient.middle_name",
    "patient.last_name",
    "patient.birth_date",
    "patient.gender",
    "patient.member_id",
    "patient.payer_id",
    "patient.phone",
    "patient.mobile",
    "patient.email",
    "patient.address",
    "patient.address2",
    "patient.city",
    "patient.state",
    "patient.zip",
    "order.physician_npi",
    "order.authorization_number",
    "document.kind",
    "document.folder",
)
"""Our neutral fields a map may send. A map can never name anything else."""
DATE_FIELDS: frozenset[str] = frozenset({"patient.birth_date"})

Format = Literal["as_is", "upper", "lower", "digits", "date_iso", "date_us"]
FORMATS: tuple[Format, ...] = get_args(Format)
FORMAT_LABELS: dict[Format, str] = {
    "as_is": "As it is",
    "upper": "UPPER CASE",
    "lower": "lower case",
    "digits": "Digits only",
    "date_iso": "Date as YYYY-MM-DD",
    "date_us": "Date as MM/DD/YYYY",
}


@dataclass(frozen=True, slots=True)
class FieldRule:
    source: str
    """One of `SOURCE_FIELDS`."""
    target: str
    """The system's own name for the field, as the client gives it."""
    required: bool = False
    format: Format = "as_is"


class FieldMapProblem(Exception):
    """Why values cannot be mapped, naming fields only, never values."""


def format_of(value: object) -> Format:
    for option in FORMATS:
        if option == value:
            return option
    raise ValidationError(f"{str(value)[:30]} is not a way of writing a value")


def check_field_rules(rules: Sequence[FieldRule]) -> tuple[FieldRule, ...]:
    if len(rules) > MAX_RULES:
        raise ValidationError(f"a field map has at most {MAX_RULES} rules")
    seen: set[str] = set()
    cleaned: list[FieldRule] = []
    for rule in rules:
        if rule.source not in SOURCE_FIELDS:
            raise ValidationError(f"{rule.source[:40]} is not a field we can send")
        target = rule.target.strip()
        if not _TARGET.match(target):
            raise ValidationError(
                "a field name of the system is letters, digits and _ . - [ ], at most 80"
            )
        if target.casefold() in seen:
            raise ValidationError(f"{target} is filled twice")
        seen.add(target.casefold())
        fmt = format_of(rule.format)
        if fmt in ("date_iso", "date_us") and rule.source not in DATE_FIELDS:
            raise ValidationError(f"{rule.source} is not a date")
        cleaned.append(FieldRule(rule.source, target, rule.required, fmt))
    return tuple(cleaned)


def _write(value: str, fmt: Format, source: str) -> str:
    if fmt == "as_is":
        return value
    if fmt == "upper":
        return value.upper()
    if fmt == "lower":
        return value.lower()
    if fmt == "digits":
        return "".join(ch for ch in value if ch.isdigit())
    try:
        day = date.fromisoformat(value[:10])
    except ValueError:
        raise FieldMapProblem(f"{source} is not a date") from None
    return day.isoformat() if fmt == "date_iso" else day.strftime("%m/%d/%Y")


def apply_field_map(rules: Sequence[FieldRule], values: Mapping[str, str]) -> dict[str, str]:
    """The values by the system's field names. A required field with no value is a
    `FieldMapProblem`; nothing is guessed."""
    out: dict[str, str] = {}
    for rule in rules:
        value = " ".join(str(values.get(rule.source, "") or "").split())
        if not value:
            if rule.required:
                raise FieldMapProblem(f"the field map needs {rule.source}, and there is none")
            continue
        written = _write(value, rule.format, rule.source)
        if written:
            out[rule.target] = written
    return out


# ---- records -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SystemSettings:
    """One client's choices for one order system."""

    tenant_id: UUID
    system: str
    enabled: tuple[Operation, ...] = ()
    """Off by default: nothing optional runs until the client switches it on."""
    field_map: tuple[FieldRule, ...] = ()
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    def is_on(self, op: Operation) -> bool:
        return op in BASE_OPERATIONS or op in self.enabled


@dataclass(frozen=True, slots=True)
class ExternalLink:
    """The id the order system gave one of our records. One per record, kind and system:
    a second "add" for the same record finds this instead of making a second patient."""

    id: UUID
    tenant_id: UUID
    system: str
    kind: LinkKind
    record_type: str
    record_id: UUID
    external_id: str
    created_at: datetime
    operation_id: UUID | None = None
    patient_external_id: str = ""
    """For an order or a document: the patient's id there, when known."""


@dataclass(frozen=True, slots=True)
class OperationRecord:
    """One attempt at one operation: who asked, what, when and what came back. Only ever
    added; a pending attempt is finished once."""

    id: UUID
    tenant_id: UUID
    system: str
    operation: Operation
    idempotency_key: str
    record_type: str
    record_id: UUID
    state: OperationState
    started_at: datetime
    attempt: int = 1
    by_user: UUID | None = None
    by_module: str = ""
    """The part of Connect Answer that asked (`intake`), or empty for a person."""
    external_id: str = ""
    patient_external_id: str = ""
    already: bool = False
    """True when the system or our links already had it, so nothing new was made."""
    problem: str = ""
    """In our own words; never a value of the record."""
    work_item_id: UUID | None = None
    finished_at: datetime | None = None
