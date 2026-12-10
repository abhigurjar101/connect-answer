"""An order type's version history and its links (t_0107).

Each change of a type's setup (its record, the old screen's setup, default lines, allowed
diagnoses, messages, device fields, links) keeps a numbered version: a read-only copy of the
whole setup as it then was, who changed it, when, and which parts changed. A save that
changes nothing keeps no version. Versions are only added to.

A type's links name the AI employee capabilities that work its orders (an employee's key,
such as `intake`, or a capability of one, such as `intake:doctor_request`) and the inventory
products (items) it uses, so the type is the registry that joins them.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import date, datetime
from enum import Enum
from typing import Any
from uuid import UUID

from connect.platform.common.errors import ValidationError

SECTIONS: tuple[str, ...] = (
    "record",
    "setup",
    "lines",
    "diagnoses",
    "messages",
    "fields",
    "links",
)
SECTION_LABEL: dict[str, str] = {
    "record": "Record",
    "setup": "Setup",
    "lines": "Default lines",
    "diagnoses": "Allowed diagnoses",
    "messages": "Messages",
    "fields": "Device fields",
    "links": "Employee and product links",
}
VOLATILE: frozenset[str] = frozenset(
    {"id", "tenant_id", "created_at", "created_by", "updated_at", "updated_by"}
)
"""Fields that change on every save without the setup changing: left out of a version."""
MAX_CAPABILITIES = 40
MAX_PRODUCTS = 200
MAX_NOTE = 500
_CAPABILITY = re.compile(r"^[a-z][a-z0-9_.-]{0,59}(:[a-z][a-z0-9_.-]{0,59})?$")


def plain(value: Any) -> Any:
    """A value as JSON keeps it, without the fields that change on every save."""
    if is_dataclass(value) and not isinstance(value, type):
        return {
            f.name: plain(getattr(value, f.name)) for f in fields(value) if f.name not in VOLATILE
        }
    if isinstance(value, Mapping):
        mapping: Mapping[Any, Any] = value  # pyright: ignore[reportUnknownVariableType]
        return {str(k): plain(v) for k, v in mapping.items() if str(k) not in VOLATILE}
    if isinstance(value, (list, tuple, set, frozenset)):
        items: Sequence[Any] = list(value)  # pyright: ignore[reportUnknownArgumentType]
        return [plain(v) for v in items]
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (UUID, date, datetime)):
        return str(value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _canon(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def changed_sections(before: Mapping[str, Any] | None, after: Mapping[str, Any]) -> tuple[str, ...]:
    """The parts of the setup that differ. Every part, for a type's first version."""
    if before is None:
        return tuple(s for s in SECTIONS if s in after)
    return tuple(
        s for s in SECTIONS if _canon(before.get(s)) != _canon(after.get(s)) and s in after
    )


@dataclass(frozen=True, slots=True)
class TypeVersion:
    id: UUID
    tenant_id: UUID
    order_type: str
    version: int
    at: datetime
    by: UUID | None
    changed: tuple[str, ...]
    snapshot: Mapping[str, Any] = field(default_factory=dict[str, Any])
    note: str = ""


@dataclass(frozen=True, slots=True)
class TypeLinks:
    tenant_id: UUID
    order_type: str
    capabilities: tuple[str, ...] = ()
    product_ids: tuple[UUID, ...] = ()
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def clean_capabilities(values: Sequence[str]) -> tuple[str, ...]:
    kept: list[str] = []
    for value in values:
        text = value.strip().lower()
        if not text:
            continue
        if not _CAPABILITY.match(text):
            raise ValidationError(
                f"{text[:60]} is not an employee capability (such as intake or"
                " intake:doctor_request)"
            )
        if text not in kept:
            kept.append(text)
    if len(kept) > MAX_CAPABILITIES:
        raise ValidationError(f"a type links at most {MAX_CAPABILITIES} capabilities")
    return tuple(kept)


def clean_products(values: Sequence[UUID]) -> tuple[UUID, ...]:
    kept = tuple(dict.fromkeys(values))
    if len(kept) > MAX_PRODUCTS:
        raise ValidationError(f"a type links at most {MAX_PRODUCTS} products")
    return kept


def clean_note(value: str) -> str:
    return " ".join(value.split())[:MAX_NOTE]
