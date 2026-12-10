"""A person's own preferences and the organization's defaults for them.

Only known keys are kept, each with its own allowed values. The first key is `ui`: which
look of the workspace a person sees, `new` (the current screens) or `classic` (the earlier
product's screens, rebuilt module by module). A person who never chose follows the
organization's default; an organization with no default follows the platform's.
"""

from __future__ import annotations

from dataclasses import dataclass

from connect.platform.common.errors import ValidationError

UI = "ui"
UI_NEW = "new"
UI_CLASSIC = "classic"

# key -> (allowed values, the platform's default)
KNOWN: dict[str, tuple[tuple[str, ...], str]] = {
    UI: ((UI_NEW, UI_CLASSIC), UI_NEW),
}


def check(key: str, value: str) -> str:
    """The value, if `key` is known and `value` is one of its values."""
    known = KNOWN.get(key)
    if known is None:
        raise ValidationError(f"unknown preference: {key}")
    allowed, _ = known
    if value not in allowed:
        raise ValidationError(f"{key} must be one of: {', '.join(allowed)}")
    return value


def platform_default(key: str) -> str:
    known = KNOWN.get(key)
    if known is None:
        raise ValidationError(f"unknown preference: {key}")
    return known[1]


@dataclass(frozen=True, slots=True)
class Preference:
    """One key as a person sees it: their own choice, the organization's default, and the
    value that applies."""

    key: str
    chosen: str | None
    organization_default: str | None

    @property
    def effective(self) -> str:
        return self.chosen or self.organization_default or platform_default(self.key)
