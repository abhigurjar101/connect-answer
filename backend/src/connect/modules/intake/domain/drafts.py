"""A person's draft of the fields they are confirming on an order (wireframe page 3, "Save
draft"). It keeps what they typed without moving the order on, and it is put back when they
come back to the same "Needs you" item. It is patient data: sealed with the case.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from connect.platform.common.errors import ValidationError

MAX_DRAFT_FIELDS = 60
MAX_DRAFT_VALUE = 300


@dataclass(frozen=True, slots=True)
class IndexDraft:
    item_id: UUID
    """The "Needs you" item the fields are for. A draft for another item is not shown."""
    values: tuple[tuple[str, str], ...]
    """Field name and the value typed so far, in the order they were typed."""
    by: UUID
    at: datetime


def clean_draft(values: Mapping[str, str], allowed: frozenset[str]) -> tuple[tuple[str, str], ...]:
    """Only the item's own fields, trimmed. Empty values are left out."""
    if len(values) > MAX_DRAFT_FIELDS:
        raise ValidationError("too many fields in the draft")
    kept: list[tuple[str, str]] = []
    for name, value in values.items():
        if name not in allowed:
            raise ValidationError(f"{name} is not a field of this item")
        text = " ".join(str(value).split())
        if len(text) > MAX_DRAFT_VALUE:
            raise ValidationError(f"keep each value under {MAX_DRAFT_VALUE} characters")
        if text:
            kept.append((name, text))
    return tuple(kept)


def draft_json(draft: IndexDraft | None) -> dict[str, Any] | None:
    if draft is None:
        return None
    return {
        "item": str(draft.item_id),
        "values": [list(pair) for pair in draft.values],
        "by": str(draft.by),
        "at": draft.at.isoformat(),
    }


def draft_of(raw: object) -> IndexDraft | None:
    """The draft as kept, or None for nothing or anything unreadable."""
    if not isinstance(raw, dict):
        return None
    data = cast(dict[str, Any], raw)
    try:
        pairs = cast(list[Any], data.get("values") or [])
        return IndexDraft(
            item_id=UUID(str(data["item"])),
            values=tuple((str(pair[0]), str(pair[1])) for pair in pairs),
            by=UUID(str(data["by"])),
            at=datetime.fromisoformat(str(data["at"])),
        )
    except KeyError, ValueError, TypeError, IndexError:
        return None
