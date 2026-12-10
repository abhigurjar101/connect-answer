"""Saved views of the order board, kept on the server (owner decision of 1 December 2026).

A view is a name and the board filters it applies, in the same keys as the board's query.
Its owner may share it with the whole team; a shared view is read-only for everyone else.
The search text is never kept: it may hold a patient's name or date of birth.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.platform.common.errors import PermissionDeniedError, ValidationError

MAX_NAME = 60
MAX_VIEWS = 30
"""At most this many views a person owns."""
MAX_VALUE = 100
MAX_CHOSEN = 50

ONE_KEYS = frozenset({"received_from", "received_to", "assignee", "confidence", "patient", "queue"})
"""Filters that take one value."""
MANY_KEYS = frozenset({"tag", "status", "payer", "order_type"})
"""Filters that take several values, as the board's query repeats them."""
LEFT_OUT = frozenset({"q"})
"""Filters a view never keeps: the search text may name a patient."""

Filters = Mapping[str, str | tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class BoardView:
    id: UUID
    tenant_id: UUID
    owner_id: UUID
    name: str
    filters: Filters
    shared: bool
    created_at: datetime
    updated_at: datetime

    def mine(self, user_id: UUID) -> bool:
        return self.owner_id == user_id


def clean_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not cleaned:
        raise ValidationError("a view needs a name")
    if len(cleaned) > MAX_NAME:
        raise ValidationError(f"a view's name is at most {MAX_NAME} characters")
    return cleaned


def _value(key: str, value: object) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"the filter {key} must be text")
    cleaned = value.strip()
    if len(cleaned) > MAX_VALUE:
        raise ValidationError(f"the filter {key} is too long")
    return cleaned


def _many(key: str, value: object) -> list[object]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list | tuple):
        return list(value)  # pyright: ignore[reportUnknownArgumentType]
    raise ValidationError(f"the filter {key} must be a list of text")


def clean_filters(raw: Mapping[str, object]) -> dict[str, str | tuple[str, ...]]:
    """The filters a view keeps: known keys only, short values, no empty parts and never
    the search text."""
    cleaned: dict[str, str | tuple[str, ...]] = {}
    for key, value in raw.items():
        if key in LEFT_OUT:
            continue
        if key in ONE_KEYS:
            one = _value(key, value)
            if one:
                cleaned[key] = one
        elif key in MANY_KEYS:
            values = _many(key, value)
            if len(values) > MAX_CHOSEN:
                raise ValidationError(f"at most {MAX_CHOSEN} values in the filter {key}")
            many = tuple(dict.fromkeys(v for v in (_value(key, item) for item in values) if v))
            if many:
                cleaned[key] = many
        else:
            raise ValidationError(f"unknown board filter: {key}")
    return cleaned


def check_owner(view: BoardView, user_id: UUID) -> None:
    """Only the owner changes or deletes a view. A shared view is read-only for others."""
    if not view.mine(user_id):
        raise PermissionDeniedError("only the person who saved this view can change it")


def check_room(owned: int) -> None:
    if owned >= MAX_VIEWS:
        raise ValidationError(f"you can keep at most {MAX_VIEWS} saved views; remove one first")


def check_unique(name: str, others: list[BoardView]) -> None:
    """A person's own views have different names (case does not count)."""
    if any(other.name.casefold() == name.casefold() for other in others):
        raise ValidationError(f'you already have a view called "{name}"')
