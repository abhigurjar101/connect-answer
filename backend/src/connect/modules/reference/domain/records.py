"""Setup records: small lists of rows with a few named fields that a client's setup screens
keep (fax shifts, report groups, a dashboard's icon...). Each list belongs to one module,
which describes it with a `RecordListDef`; the values are plain stored values, checked here
against the list's fields. A list that needs behaviour gets its own tables in its module.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

FieldKind = Literal[
    "text", "long_text", "number", "date", "time", "email", "bool", "choice", "choices", "image"
]
"""`choice` is one value, `choices` several. With no fixed `choices` on the field, the screen
offers the values (people, rule sets, another list's rows) and any value up to the field's
length is kept. `image` is a small picture as a `data:image/...;base64,` address."""

MAX_RECORDS = 2000
MAX_CHOICES = 200
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_IMAGE = re.compile(r"^data:image/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/=]+$")


@dataclass(frozen=True, slots=True)
class FieldDef:
    name: str
    label: str
    kind: FieldKind = "text"
    required: bool = False
    max_length: int = 200
    choices: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None


@dataclass(frozen=True, slots=True)
class RecordListDef:
    """One list. `unique` names a field whose value appears once in the list (the list's
    key, such as the record another module's row it extends)."""

    owner: str
    key: str
    label: str
    fields: tuple[FieldDef, ...]
    unique: str = ""
    personal: bool = False
    """Each person keeps their own rows (a profile, a ticket they sent): any member may add
    and change their own, and sees only theirs."""


Value = str | float | bool | list[str] | None


@dataclass(frozen=True, slots=True)
class SetupRecord:
    id: UUID
    owner: str
    key: str
    active: bool
    values: Mapping[str, Value]
    created_at: datetime
    updated_at: datetime
    created_by: UUID | None = None
    updated_by: UUID | None = None


def clean_values(definition: RecordListDef, values: Mapping[str, object]) -> dict[str, Value]:
    """The values a client saved, each checked against its field. Unknown names are refused
    so a typo is never stored silently."""
    known = {item.name: item for item in definition.fields}
    for name in values:
        if name not in known:
            raise ValidationError(f"{definition.label} has no field {name}")
    cleaned: dict[str, Value] = {}
    for item in definition.fields:
        value = _clean(item, values.get(item.name))
        if item.required and value in (None, "", []):
            raise ValidationError(f"{item.label} is required")
        cleaned[item.name] = value
    return cleaned


def check_unique(
    definition: RecordListDef,
    values: Mapping[str, Value],
    others: Sequence[SetupRecord],
) -> None:
    """Refuse a second row with the same value in the list's `unique` field."""
    if not definition.unique:
        return
    mine = values.get(definition.unique)
    if mine in (None, ""):
        return
    wanted = str(mine).casefold()
    for other in others:
        if str(other.values.get(definition.unique) or "").casefold() == wanted:
            label = next(f.label for f in definition.fields if f.name == definition.unique)
            raise ValidationError(f"{label} {mine} is already in the list")


def _clean(item: FieldDef, raw: object) -> Value:
    kind = item.kind
    if kind == "bool":
        if raw in (None, ""):
            return False
        if not isinstance(raw, bool):
            raise ValidationError(f"{item.label} is yes or no")
        return raw
    if kind == "number":
        return _number(item, raw)
    if kind == "choices":
        return _choices(item, raw)
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValidationError(f"{item.label} is text")
    if kind == "image":
        if raw and (len(raw) > item.max_length or not _IMAGE.match(raw)):
            raise ValidationError(f"{item.label} is a PNG, JPEG, GIF or WebP picture, small")
        return raw
    text = raw.strip() if kind == "long_text" else " ".join(raw.split())
    limit = item.max_length
    if len(text) > limit:
        raise ValidationError(f"{item.label} is at most {limit} characters")
    if not text:
        return ""
    if kind == "date":
        try:
            date.fromisoformat(text)
        except ValueError:
            raise ValidationError(f"{item.label} is a date (YYYY-MM-DD)") from None
    elif kind == "time":
        try:
            text = time.fromisoformat(text).strftime("%H:%M")
        except ValueError:
            raise ValidationError(f"{item.label} is a time of day (HH:MM)") from None
    elif kind == "email" and not _EMAIL.match(text):
        raise ValidationError(f"{item.label} is not an email address")
    elif kind == "choice" and item.choices and text not in item.choices:
        raise ValidationError(f"{text} is not a choice for {item.label}")
    return text


def _number(item: FieldDef, raw: object) -> float | None:
    if raw in (None, ""):
        return None
    if isinstance(raw, bool):
        raise ValidationError(f"{item.label} is a number")
    if isinstance(raw, str):
        try:
            raw = float(raw)
        except ValueError:
            raise ValidationError(f"{item.label} is a number") from None
    if not isinstance(raw, int | float):
        raise ValidationError(f"{item.label} is a number")
    value = float(raw)
    if item.minimum is not None and value < item.minimum:
        raise ValidationError(f"{item.label} is at least {item.minimum:g}")
    if item.maximum is not None and value > item.maximum:
        raise ValidationError(f"{item.label} is at most {item.maximum:g}")
    return value


def _choices(item: FieldDef, raw: object) -> list[str]:
    if raw in (None, ""):
        return []
    if not isinstance(raw, list | tuple):
        raise ValidationError(f"{item.label} is a list of choices")
    found: list[str] = []
    for value in raw:  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(value, str) or not value.strip() or len(value) > item.max_length:
            raise ValidationError(f"{item.label} holds a value that is not a choice")
        if item.choices and value not in item.choices:
            raise ValidationError(f"{value} is not a choice for {item.label}")
        if value not in found:
            found.append(value.strip())
    if len(found) > MAX_CHOICES:
        raise ValidationError(f"{item.label} holds at most {MAX_CHOICES} choices")
    return found
