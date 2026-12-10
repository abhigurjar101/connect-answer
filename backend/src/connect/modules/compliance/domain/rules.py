"""The usage pattern a device must meet, as a rule set a person approves in `rules`.

"At least X minutes of use on Y percent of the days within any Z consecutive days in the
first N days." No threshold is written in code: each is a value of an approved rule set
of the kind `usage_pattern`, for a payer and an item code, or for the whole organization.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from connect.platform.common.errors import ValidationError

OWNER = "compliance"
USAGE_RULES = "usage_pattern"
USAGE_SCOPE = ("payer_id", "code")

_FIELDS: dict[str, tuple[int, int, str]] = {
    "min_minutes": (1, 1440, "the minutes of use that make a day count"),
    "percent": (1, 100, "the share of days that must count"),
    "window_days": (1, 366, "the days in a window"),
    "within_days": (1, 3660, "the days from setup the pattern must be met in"),
    "at_risk_slack_days": (0, 366, "the spare days below which a device is at risk"),
    "grace_days": (0, 60, "the days late data is waited for after the period"),
}
_DEFAULTS = {"at_risk_slack_days": 3, "grace_days": 7}

USAGE_RULES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["min_minutes", "percent", "window_days", "within_days"],
    "additionalProperties": False,
    "properties": {
        key: {"type": "integer", "minimum": low, "maximum": high, "description": text}
        for key, (low, high, text) in _FIELDS.items()
    },
}


@dataclass(frozen=True, slots=True)
class UsageRule:
    min_minutes: int
    percent: int
    window_days: int
    within_days: int
    at_risk_slack_days: int = 3
    grace_days: int = 7
    rule_set_id: UUID | None = None
    version: int = 0

    @property
    def days_required(self) -> int:
        """Days in a window that must count: the share rounded up."""
        return math.ceil(self.percent * self.window_days / 100)


def clean_usage_rules(body: Mapping[str, Any]) -> dict[str, Any]:
    unknown = set(body) - set(_FIELDS)
    if unknown:
        raise ValidationError(f"a usage pattern has no {sorted(unknown)[0]}")
    cleaned: dict[str, Any] = {}
    for key, (low, high, text) in _FIELDS.items():
        value = body.get(key, _DEFAULTS.get(key))
        if value is None:
            raise ValidationError(f"give {text}")
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValidationError(f"{text} is a whole number")
        if not low <= value <= high:
            raise ValidationError(f"{text} is {low} to {high}")
        cleaned[key] = value
    if cleaned["window_days"] > cleaned["within_days"]:
        raise ValidationError("a window cannot be longer than the days it must fit in")
    return cleaned


def usage_rule(
    body: Mapping[str, Any], *, rule_set_id: UUID | None = None, version: int = 0
) -> UsageRule:
    cleaned = clean_usage_rules(body)
    return UsageRule(
        min_minutes=cleaned["min_minutes"],
        percent=cleaned["percent"],
        window_days=cleaned["window_days"],
        within_days=cleaned["within_days"],
        at_risk_slack_days=cleaned["at_risk_slack_days"],
        grace_days=cleaned["grace_days"],
        rule_set_id=rule_set_id,
        version=version,
    )
