"""A list of values: what it is, the values it starts with, and the rules for a client's own.

A module that owns lists describes each one with a `ListDef`. A client may replace the
values of a list it may edit; a list with no saved values uses its starting values.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from connect.platform.common.errors import ValidationError

MAX_OPTIONS = 600
MAX_CODE = 40
MAX_LABEL = 200

Origin = Literal["existing", "partial", "standard", "empty"]
"""Where a list's starting values came from, for the `origin` of a `ListDef`."""

ORIGIN_NOTE: dict[Origin, str] = {
    "existing": "Carried over from the existing Connect Answer.",
    "partial": "Partly carried over. The rest is in the existing database and was not shared.",
    "standard": "Not in the existing code. Starts with common standard values.",
    "empty": "The values are in the existing database and were not shared. Add them here.",
}


@dataclass(frozen=True, slots=True)
class Option:
    code: str
    label: str
    active: bool = True


@dataclass(frozen=True, slots=True)
class ListDef:
    """One list. `owner` is the module it belongs to, such as "intake". `origin` is a short
    tag for where the starting values came from and `note` says it in words; both are
    only shown to people."""

    owner: str
    key: str
    label: str
    group: str
    options: tuple[Option, ...]
    editable: bool = True
    origin: str = ""
    note: str = ""


def options_from(text: str) -> tuple[Option, ...]:
    """`CODE=Label; CODE=Label`. A bare word is both the code and the label."""
    found: list[Option] = []
    for part in text.split(";"):
        part = part.strip()
        if not part:
            continue
        code, _, label = part.partition("=")
        found.append(Option(code.strip(), (label or code).strip()))
    return tuple(found)


def clean_options(options: Sequence[Option]) -> tuple[Option, ...]:
    """A list a client saved: every code once, every option named."""
    if len(options) > MAX_OPTIONS:
        raise ValidationError(f"a list can hold at most {MAX_OPTIONS} values")
    seen: set[str] = set()
    cleaned: list[Option] = []
    for option in options:
        code, label = option.code.strip(), option.label.strip()
        if not code or not label:
            raise ValidationError("each value needs a code and a name")
        if len(code) > MAX_CODE or len(label) > MAX_LABEL:
            raise ValidationError(f"the value {code[:MAX_CODE]} is too long")
        if code.casefold() in seen:
            raise ValidationError(f"the code {code} is listed twice")
        seen.add(code.casefold())
        cleaned.append(Option(code, label, option.active))
    return tuple(cleaned)


def merged(
    definitions: Sequence[ListDef], overrides: Mapping[str, Sequence[Option]]
) -> tuple[ListDef, ...]:
    """Every list, with a client's own values (by list key) in place of the starting ones."""
    return tuple(
        replace(item, options=tuple(overrides[item.key])) if item.key in overrides else item
        for item in definitions
    )


def label_of(lists: Sequence[ListDef], key: str, code: str) -> str:
    """The name for a code, or the code itself when the list does not hold it."""
    for item in lists:
        if item.key == key:
            return next((o.label for o in item.options if o.code == code), code)
    return code


def allows(lists: Sequence[ListDef], key: str, code: str) -> bool:
    """Whether a code may be saved in a field that uses this list. An empty value is
    always allowed, and so is any value while the list itself is still empty."""
    if not code:
        return True
    for item in lists:
        if item.key == key:
            return not item.options or any(o.code == code and o.active for o in item.options)
    return False
