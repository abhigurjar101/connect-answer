"""The rule test bench's golden cases: what a person types, checked, and a case made from a
past order keeping only the facts the rules tried need, never free text.

A golden case holds structured facts only (`bench.CaseFacts`): scope values (payer, plan,
order type, payer class, the patient's home state or county), item codes, field values,
document kinds, the fields read and the readings a qualification requirement compares.

- **Typed by a person** (invented or approved test orders): a value of a field that names a
  person (a name, a member id, an address) must be a token such as `name-1`, so no real
  identifier is typed in; texts are short.
- **Made from a past order**: only the facts the chosen rules read are kept (`Needs`). A
  name or an identifier becomes a token (the same text the same token, so a "names match"
  check still works); every date moves by one offset for the whole case (so every
  comparison between two of its dates holds); a reading keeps only yes or no, a date or a
  number with its unit; any other text is dropped. The order's id is kept to say where the
  case came from.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Literal, cast
from uuid import UUID

from connect.modules.rules.domain.bench import (
    CaseFacts,
    FactValue,
    Needs,
    Outcome,
    Reading,
    outcome_of,
)
from connect.modules.rules.domain.custom import name_key
from connect.platform.common.errors import ValidationError

Origin = Literal["invented", "order"]

MAX_NAME = 200
MAX_NOTE = 1000
MAX_SCOPE = 20
MAX_ITEMS = 50
MAX_VALUES = 100
MAX_DOCUMENTS = 30
MAX_READ = 200
MAX_TEXT = 120
MAX_KINDS = 30
CONFIDENCES: tuple[str, ...] = ("high", "medium", "low", "confirmed")

_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_FACT = re.compile(r"^[a-z][a-z0-9_.:\-]{0,99}$")
_KIND = re.compile(r"^[a-z][a-z0-9_]*/[a-z][a-z0-9_]*$")
_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,19}$")
_TOKEN = re.compile(r"^[a-z]+-\d{1,4}$")
_LOWER_CODE = re.compile(r"^[a-z0-9_]{1,40}$")
_NUMBER_UNIT = re.compile(r"(-?\d+(?:\.\d+)?)\s*(%|[A-Za-z]{1,12}(?:/[A-Za-z]{1,8})?)?")
_US_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
YES_NO = frozenset({"yes", "no", "y", "n", "true", "false"})

IDENTIFYING: tuple[str, ...] = (
    "first_name",
    "last_name",
    "patient_name",
    "physician_name",
    "member_id",
    "group_number",
    "address",
    "city",
    "phone",
    "email",
    "mrn",
    "ssn",
)
"""A field whose name ends with one of these names a person or identifies one."""

KEPT_TEXT: frozenset[str] = frozenset(
    {
        "order.order_type",
        "payer.class",
        "patient.state",
        "patient.county",
        "patient.zip",
        "delivery.type",
        "order.prescriber_npi",
    }
)
"""Text fields kept as they are when a rule reads them: codes, not words about a person.
A doctor's NPI is a public number of the doctor, not of the patient."""


def identifying(name: str) -> bool:
    plain = name.split(":")[-1].split(".")[-1]
    return any(plain == word or plain.endswith(f"_{word}") for word in IDENTIFYING)


@dataclass(frozen=True, slots=True)
class GoldenCase:
    id: UUID
    tenant_id: UUID
    name: str
    facts: CaseFacts
    created_at: datetime
    updated_at: datetime
    expected: Mapping[str, Outcome] = field(default_factory=dict[str, Outcome])
    kinds: tuple[str, ...] = ()
    origin: Origin = "invented"
    source_order_id: UUID | None = None
    active: bool = True
    note: str = ""
    created_by: UUID | None = None
    updated_by: UUID | None = None


# ---- cleaning what a person sends ------------------------------------------------------


def _text(value: object, what: str, limit: int = MAX_TEXT) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        raise ValidationError(f"{what} can be at most {limit} characters")
    return text


def clean_name(value: object) -> str:
    text = _text(value, "a case's name", MAX_NAME)
    if not text:
        raise ValidationError("give the case a name")
    return text


def clean_note(value: object) -> str:
    return _text(value, "a note", MAX_NOTE)


def _mapping(raw: object, what: str) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ValidationError(f"{what} is an object of names and values")
    return {str(k): v for k, v in cast(Mapping[object, Any], raw).items()}


def _strings(raw: object, what: str, limit: int) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list | tuple):
        raise ValidationError(f"{what} is a list")
    found = [" ".join(str(v).split()) for v in cast(Sequence[object], raw)]
    if len(found) > limit:
        raise ValidationError(f"{what} can hold at most {limit}")
    return [v for v in found if v]


def clean_kinds(raw: object) -> tuple[str, ...]:
    found = _strings(raw, "the kinds", MAX_KINDS)
    for key in found:
        if not _KIND.match(key):
            raise ValidationError(f"{key} is not a kind: write owner/kind, like rules/custom_check")
    return tuple(dict.fromkeys(found))


def clean_expected(raw: object) -> dict[str, Outcome]:
    entries = _mapping(raw, "the expected results")
    if len(entries) > MAX_KINDS:
        raise ValidationError(f"at most {MAX_KINDS} expected results")
    found: dict[str, Outcome] = {}
    for key, value in entries.items():
        if key != "*" and not _KIND.match(key):
            raise ValidationError(f"{key} is not a kind: write owner/kind, or * for every kind")
        outcome = outcome_of(value)
        if outcome is None:
            raise ValidationError(
                f"{value} is not a result: pass, fail, review, not_applicable, applies or not_run"
            )
        found[key] = outcome
    return found


def _fact_value(name: str, value: object) -> FactValue:
    if value is None or isinstance(value, bool | int | float):
        return value  # pyright: ignore[reportReturnType]
    if isinstance(value, list | tuple):
        items = _strings(value, f"the fact {name}", MAX_ITEMS)
        for item in items:
            if not _CODE.match(item):
                raise ValidationError(f"the fact {name} lists codes only (letters and digits)")
        return tuple(items)
    if isinstance(value, str):
        text = _text(value, f"the fact {name}")
        if identifying(name) and text and not _TOKEN.match(text):
            raise ValidationError(
                f"{name} names a person: write a token such as name-1 instead of a real value"
            )
        return text
    raise ValidationError(f"the fact {name} must be text, a number, yes/no, a list or empty")


def clean_facts(raw: object) -> CaseFacts:
    """A case's facts as a person typed them, checked. Raises `ValidationError`."""
    data = _mapping(raw, "the facts")
    unknown = set(data) - {"scope", "items", "values", "documents", "read", "readings"}
    if unknown:
        raise ValidationError(f"the facts have no part {sorted(unknown)[0]}")
    scope_raw = _mapping(data.get("scope"), "the scope")
    if len(scope_raw) > MAX_SCOPE:
        raise ValidationError(f"at most {MAX_SCOPE} scope values")
    scope: dict[str, str] = {}
    for key, value in scope_raw.items():
        if not _KEY.match(key):
            raise ValidationError(f"{key} is not a scope key (snake_case)")
        text = _text(value, key, 80)
        if "|" in text or "=" in text:
            raise ValidationError(f"{key} cannot hold | or =")
        if text:
            scope[key] = text
    items = [code.upper() for code in _strings(data.get("items"), "the items", MAX_ITEMS)]
    for code in items:
        if not _CODE.match(code):
            raise ValidationError(f"{code} is not an item code")
    values_raw = _mapping(data.get("values"), "the values")
    if len(values_raw) > MAX_VALUES:
        raise ValidationError(f"at most {MAX_VALUES} values")
    values: dict[str, FactValue] = {}
    for name, value in values_raw.items():
        if not _FACT.match(name):
            raise ValidationError(f"{name} is not a fact name")
        values[name] = _fact_value(name, value)
    documents = _strings(data.get("documents"), "the documents", MAX_DOCUMENTS)
    for kind in documents:
        if not _KEY.match(kind):
            raise ValidationError(f"{kind} is not a document kind")
    read = _strings(data.get("read"), "the fields read", MAX_READ)
    for name in read:
        if not _FACT.match(name):
            raise ValidationError(f"{name} is not a field name")
    readings_raw = _mapping(data.get("readings"), "the readings")
    if len(readings_raw) > MAX_READ:
        raise ValidationError(f"at most {MAX_READ} readings")
    readings: dict[str, Reading] = {}
    for name, entry in readings_raw.items():
        if not _FACT.match(name):
            raise ValidationError(f"{name} is not a field name")
        item = _mapping(entry, f"the reading {name}")
        text = _text(item.get("text"), f"the reading {name}")
        if identifying(name) and text and not _TOKEN.match(text):
            raise ValidationError(
                f"{name} names a person: write a token such as name-1 instead of a real value"
            )
        confidence = str(item.get("confidence") or "high")
        if confidence not in CONFIDENCES:
            raise ValidationError(f"a reading's confidence is one of {', '.join(CONFIDENCES)}")
        kinds = _strings(item.get("documents"), f"the documents of {name}", MAX_DOCUMENTS)
        readings[name] = Reading(text, confidence, tuple(kinds))
    return CaseFacts(
        scope=scope,
        items=tuple(dict.fromkeys(items)),
        values=values,
        documents=tuple(dict.fromkeys(documents)),
        read=tuple(dict.fromkeys(read)),
        readings=readings,
    )


# ---- kept as JSON ---------------------------------------------------------------------


def _json_value(value: FactValue) -> Any:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, tuple):
        return list(value)
    return value


def facts_json(facts: CaseFacts) -> dict[str, Any]:
    return {
        "scope": dict(facts.scope),
        "items": list(facts.items),
        "values": {k: _json_value(v) for k, v in facts.values.items()},
        "documents": list(facts.documents),
        "read": list(facts.read),
        "readings": {
            k: {"text": r.text, "confidence": r.confidence, "documents": list(r.documents)}
            for k, r in facts.readings.items()
        },
    }


def facts_of(raw: object) -> CaseFacts:
    """Facts kept as JSON, read back. Kept facts were checked when written."""
    data = _mapping(raw, "the facts")
    values: dict[str, FactValue] = {}
    for name, value in _mapping(data.get("values"), "the values").items():
        if isinstance(value, list):
            values[name] = tuple(str(v) for v in cast(list[object], value))
        elif value is None or isinstance(value, str | int | float | bool):
            values[name] = value
    readings: dict[str, Reading] = {}
    for name, entry in _mapping(data.get("readings"), "the readings").items():
        item = _mapping(entry, "a reading")
        readings[name] = Reading(
            str(item.get("text") or ""),
            str(item.get("confidence") or "high"),
            tuple(str(v) for v in cast(list[object], item.get("documents") or [])),
        )
    return CaseFacts(
        scope={k: str(v) for k, v in _mapping(data.get("scope"), "the scope").items()},
        items=tuple(str(v) for v in cast(list[object], data.get("items") or [])),
        values=values,
        documents=tuple(str(v) for v in cast(list[object], data.get("documents") or [])),
        read=tuple(str(v) for v in cast(list[object], data.get("read") or [])),
        readings=readings,
    )


# ---- a case made from a past order -----------------------------------------------------


def merge_needs(found: Sequence[Needs]) -> Needs:
    return Needs(
        scope=tuple(dict.fromkeys(k for n in found for k in n.scope)),
        values=tuple(dict.fromkeys(k for n in found for k in n.values)),
        documents=any(n.documents for n in found),
        read=tuple(dict.fromkeys(k for n in found for k in n.read)),
    )


def _date_of(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        try:
            return date.fromisoformat(text[:10]) if len(text) >= 10 else None
        except ValueError:
            pass
        match = _US_DATE.match(text)
        if match:
            try:
                return date(int(match[3]), int(match[1]), int(match[2]))
            except ValueError:
                return None
    return None


class _Tokens:
    """The same text, the same token, within one case."""

    def __init__(self) -> None:
        self._seen: dict[str, str] = {}

    def of(self, name: str, text: str) -> str:
        key = name_key(text)
        if not key:
            return ""
        prefix = "name" if name.endswith(("name", "first_name", "last_name")) else "id"
        found = self._seen.get(f"{prefix}:{key}")
        if found is None:
            found = f"{prefix}-{sum(1 for k in self._seen if k.startswith(prefix)) + 1}"
            self._seen[f"{prefix}:{key}"] = found
        return found


def _safe_text(text: str, shift: timedelta, *, unit: bool) -> str:
    """Yes or no, a date moved by the offset, or a number (with its unit for a reading).
    Anything else is not kept."""
    plain = " ".join(text.split()).lower()
    if plain in YES_NO:
        return plain
    day = _date_of(text)
    if day is not None:
        return (day + shift).isoformat()
    match = _NUMBER_UNIT.search(text)
    if match is None:
        return ""
    number = match[1]
    return f"{number} {match[2]}" if unit and match[2] else number


def _safe_value(name: str, value: FactValue, shift: timedelta, tokens: _Tokens) -> FactValue:
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, date):
        return (value + shift).isoformat()
    if isinstance(value, tuple):
        return tuple(v for v in value if _CODE.match(v))
    text = " ".join(value.split())
    if identifying(name):
        return tokens.of(name, text) or None
    if name in KEPT_TEXT or name.endswith("npi"):
        return text[:80]
    day = _date_of(text)
    if day is not None:
        return (day + shift).isoformat()
    if _LOWER_CODE.match(text):
        return text
    return _safe_text(text, shift, unit=False) or None


def from_order(facts: CaseFacts, needs: Needs, shift_days: int, today: date) -> CaseFacts:
    """Only what the rules read, with no free text (see the module's words). `shift_days`
    moves every date of the case by the same number of days, today's too, so a check
    comparing a date with today still holds."""
    shift = timedelta(days=shift_days)
    tokens = _Tokens()
    scope = {k: v for k, v in facts.scope.items() if k in needs.scope and v}
    values: dict[str, FactValue] = {}
    for name in needs.values:
        if name in ("order.items", "documents"):
            continue
        if name in facts.values:
            kept = _safe_value(name, facts.values[name], shift, tokens)
            if kept is not None and kept != "":
                values[name] = kept
    if "today" in needs.values:
        values["today"] = (today + shift).isoformat()
    readings: dict[str, Reading] = {}
    for name in needs.read:
        found = facts.readings.get(name)
        if found is None:
            continue
        text = (
            tokens.of(name, found.text)
            if identifying(name)
            else _safe_text(found.text, shift, unit=True)
        )
        if text:
            readings[name] = Reading(text, found.confidence, found.documents)
    return CaseFacts(
        scope=scope,
        items=facts.items,
        values=values,
        documents=facts.documents if needs.documents else (),
        read=tuple(name for name in facts.read if name in needs.read),
        readings=readings,
    )
