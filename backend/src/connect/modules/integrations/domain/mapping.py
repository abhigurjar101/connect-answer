"""Field maps: which field of a connection's message goes to which field of a record.

A field map belongs to one connection and one message kind and is versioned: a change is a
new version, the old ones stay, and a message keeps the version it was mapped with. Each
rule takes a field of the payload by its path (`patient.name.last`, `items`) to one of the
fields below. The fields a module takes are fixed here, in code; a map can never name a
column.

Mapping is pure: the same payload and map give the same values, or the same problem. No
value is guessed: a required field missing, a date that is not a date or a list of items
that is not one is a problem a person looks at.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from uuid import UUID

from connect.platform.common.errors import ValidationError

TARGETS: dict[str, str] = {
    "contact.external_id": "text",
    "contact.first_name": "text",
    "contact.middle_name": "text",
    "contact.last_name": "text",
    "contact.dob": "date",
    "contact.gender": "text",
    "contact.phone": "text",
    "contact.mobile": "text",
    "contact.email": "text",
    "contact.address": "text",
    "contact.address2": "text",
    "contact.city": "text",
    "contact.state": "text",
    "contact.zip": "text",
    "order.external_id": "text",
    "order.order_type": "text",
    "order.order_date": "date",
    "order.needed_date": "date",
    "order.prescriber_name": "text",
    "order.prescriber_npi": "text",
    "order.items": "items",
    "document.reference": "text",
    "document.kind": "text",
    "document.title": "text",
    "policy.payer_id": "text",
    "policy.level": "text",
    "policy.member_id": "text",
    "policy.group_number": "text",
    "policy.starts": "date",
    "policy.ends": "date",
}
"""Every field a message may fill, by group (`contact`, `order`, `document`, `policy`) and
its type."""
GROUP_NEEDS: dict[str, tuple[str, ...]] = {
    "contact": (),
    "order": (),
    "document": ("reference",),
    "policy": ("payer_id", "level"),
}
"""What each group needs before anything is made from it. A person is matched or added by
the service's own rules (`records.MATCH_REQUIRED`)."""

MAX_RULES = 80
MAX_TEXT = 200
MAX_ITEMS = 50
_PATH = re.compile(r"^[A-Za-z0-9_]{1,60}(\.[A-Za-z0-9_]{1,60}){0,7}$")


@dataclass(frozen=True, slots=True)
class Rule:
    path: str
    """Where the value is in the payload, by dotted names."""
    target: str
    """One of `TARGETS`."""
    required: bool = False
    default: str = ""
    """Used when the payload has no value; never for a required field."""


@dataclass(frozen=True, slots=True)
class FieldMap:
    id: UUID
    tenant_id: UUID
    connection_id: UUID
    kind: str
    version: int
    rules: tuple[Rule, ...]
    created_at: datetime
    created_by: UUID | None = None
    note: str = ""


@dataclass(frozen=True, slots=True)
class MappedItem:
    code: str
    quantity: int = 1


@dataclass(frozen=True, slots=True)
class Mapped:
    """The values a message gives, by group. Empty groups are left out."""

    groups: Mapping[str, Mapping[str, Any]] = field(default_factory=dict[str, Any])

    def group(self, name: str) -> Mapping[str, Any]:
        return self.groups.get(name, {})

    def has(self, name: str) -> bool:
        return bool(self.groups.get(name))


class MappingProblem(Exception):
    """Why a message cannot be mapped, in words without any of its values."""


def check_rules(rules: Sequence[Rule]) -> tuple[Rule, ...]:
    if not rules:
        raise ValidationError("a field map has at least one rule")
    if len(rules) > MAX_RULES:
        raise ValidationError(f"a field map has at most {MAX_RULES} rules")
    seen: set[str] = set()
    cleaned: list[Rule] = []
    for rule in rules:
        path = rule.path.strip()
        if not _PATH.match(path):
            raise ValidationError("a path is names of letters, digits and _ joined by .")
        if rule.target not in TARGETS:
            raise ValidationError(f"{rule.target[:40]} is not a field a message may fill")
        if rule.target in seen:
            raise ValidationError(f"{rule.target} is filled twice")
        seen.add(rule.target)
        default = " ".join(rule.default.split())
        if rule.required and default:
            raise ValidationError(f"{rule.target} is required, so it has no default")
        if len(default) > MAX_TEXT:
            raise ValidationError(f"a default is at most {MAX_TEXT} characters")
        if default and TARGETS[rule.target] != "text":
            raise ValidationError(f"{rule.target} takes no default")
        cleaned.append(Rule(path=path, target=rule.target, required=rule.required, default=default))
    return tuple(cleaned)


def _find(payload: Mapping[str, Any], path: str) -> Any:
    value: Any = payload
    for name in path.split("."):
        if not isinstance(value, Mapping):
            return None
        value = value.get(name)  # pyright: ignore[reportUnknownMemberType]
    return value


def _text(value: Any, target: str) -> str:
    if isinstance(value, bool | list | dict):
        raise MappingProblem(f"{target} is not a plain value")
    text = " ".join(str(value).split())
    if len(text) > MAX_TEXT:
        raise MappingProblem(f"{target} is longer than {MAX_TEXT} characters")
    return text


def _date(value: Any, target: str) -> str:
    text = _text(value, target)
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        raise MappingProblem(f"{target} is not a date (year-month-day)") from None


def _items(value: Any, target: str) -> tuple[MappedItem, ...]:
    if not isinstance(value, list):
        raise MappingProblem(f"{target} is not a list")
    if len(value) > MAX_ITEMS:  # pyright: ignore[reportUnknownArgumentType]
        raise MappingProblem(f"{target} has more than {MAX_ITEMS} items")
    found: list[MappedItem] = []
    for item in value:  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(item, Mapping):
            raise MappingProblem(f"each of {target} is an object with a code")
        code = "".join(str(item.get("code") or "").split()).upper()  # pyright: ignore
        quantity = item.get("quantity", 1)  # pyright: ignore[reportUnknownMemberType]
        if not code or len(code) > 20:
            raise MappingProblem(f"each of {target} has a code of 1 to 20 characters")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or not 0 < quantity <= 9999:
            raise MappingProblem(f"each of {target} has a whole quantity from 1 to 9999")
        found.append(MappedItem(code=code, quantity=quantity))
    return tuple(found)


def map_payload(rules: Sequence[Rule], payload: Mapping[str, Any]) -> Mapped:
    """The values the payload gives for each rule. Raises `MappingProblem`."""
    groups: dict[str, dict[str, Any]] = {}
    given: set[str] = set()
    for rule in rules:
        raw = _find(payload, rule.path)
        defaulted = False
        if raw is None or raw == "" or raw == []:
            if rule.required:
                raise MappingProblem(f"the message has no {rule.target}")
            if not rule.default:
                continue
            raw, defaulted = rule.default, True
        kind = TARGETS[rule.target]
        group, name = rule.target.split(".", 1)
        value: Any
        if kind == "date":
            value = _date(raw, rule.target)
        elif kind == "items":
            value = _items(raw, rule.target)
        else:
            value = _text(raw, rule.target)
        if value in ("", ()):
            continue
        groups.setdefault(group, {})[name] = value
        if not defaulted:
            given.add(group)
    # A group only defaults filled is not in the message at all.
    groups = {name: values for name, values in groups.items() if name in given}
    for group, needs in GROUP_NEEDS.items():
        if group in groups:
            for name in needs:
                if name not in groups[group]:
                    raise MappingProblem(f"the message has no {group}.{name}")
    return Mapped(groups=groups)
