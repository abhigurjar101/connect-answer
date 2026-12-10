"""Per-payer prescription requirements as approved rule data (wave 3, master prompt v4 7).

Intake's prescription checklist is fixed in its code: every item of a standard written order
blocks when missing, except the length of need, which only warns. A payer may ask more or
less: a rule set of the kind `rx_requirements` says, for a payer (and, when it names one, a
plan), which items block (`required`) and which only warn (`warn`). Items it does not name
keep the fixed level.

It is read only when the organization switches it on (`rx_payer_rules`, off for every
organization) after a preview; until then the fixed checklist runs as today. Like every rule
set, a draft is approved by a person with the organization's approver permission.

The item keys are Intake's (`intake/domain/order_checks.py`, `RX_ITEMS`); `rules` imports no
other module, so they are written here and a test outside checks they match.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from connect.modules.rules.domain.custom import OWNER
from connect.modules.rules.domain.rules import RuleKind
from connect.platform.common.errors import ValidationError

RX_REQUIREMENTS = "rx_requirements"
RX_SCOPE: tuple[str, ...] = ("payer_id", "plan_id")
RX_REQUIRED_SCOPE: tuple[str, ...] = ("payer_id",)
RX_KEYS: tuple[str, ...] = (
    "patient",
    "items",
    "npi",
    "signature",
    "signature_date",
    "length_of_need",
)
RX_KEY_LABELS: dict[str, str] = {
    "patient": "Patient name / DOB",
    "items": "Item & quantity",
    "npi": "NPI valid / enrolled",
    "signature": "Practitioner signature",
    "signature_date": "Signature date legible",
    "length_of_need": "Length of need",
}
RX_LEVELS: tuple[str, ...] = ("required", "warn")
DEFAULT_LEVELS: dict[str, str] = {
    k: ("warn" if k == "length_of_need" else "required") for k in RX_KEYS
}
"""What Intake's fixed checklist does today."""

RX_SWITCH = "rx_payer_rules"
"""The organization's switch that makes Intake read these rule sets. Off for everyone."""

RX_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["items"],
    "properties": {
        "items": {
            "type": "object",
            "propertyNames": {"enum": list(RX_KEYS)},
            "additionalProperties": {"enum": list(RX_LEVELS)},
        },
        "note": {"type": "string"},
    },
}


def clean_rx_requirements(body: Mapping[str, Any]) -> dict[str, Any]:
    raw = body.get("items")
    if not isinstance(raw, dict) or not raw:
        raise ValidationError("name at least one prescription item and its level")
    items: dict[str, str] = {}
    for key, value in cast(dict[str, Any], raw).items():
        name = str(key).strip()
        if name not in RX_KEYS:
            raise ValidationError(f"{name} is not an item of the prescription checklist")
        level = str(value or "").strip()
        if level not in RX_LEVELS:
            raise ValidationError(f"{name}: choose required or warn")
        items[name] = level
    note = " ".join(str(body.get("note") or "").split())[:500]
    cleaned: dict[str, Any] = {"items": items}
    if note:
        cleaned["note"] = note
    return cleaned


def levels_of(body: Mapping[str, Any]) -> dict[str, str]:
    """Every item's level under the rule set: its own, else the fixed one."""
    items = cast(dict[str, str], body.get("items") or {})
    return {key: items.get(key, DEFAULT_LEVELS[key]) for key in RX_KEYS}


def differences(body: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    """(item, today's level, the rule set's level) for each item it changes."""
    levels = levels_of(body)
    return [(k, DEFAULT_LEVELS[k], levels[k]) for k in RX_KEYS if levels[k] != DEFAULT_LEVELS[k]]


def _scope_value(key: str, value: str) -> str:
    return value.upper() if key == "plan_id" else value


RX_RULE_KIND = RuleKind(
    owner=OWNER,
    key=RX_REQUIREMENTS,
    label="Prescription requirements (per payer)",
    scope_keys=RX_SCOPE,
    validate=clean_rx_requirements,
    required=RX_REQUIRED_SCOPE,
    schema=RX_SCHEMA,
    description="For a payer, and when named a plan (its plan number), which items of the"
    " prescription checklist block an order (required) and which only warn. Items not named"
    " keep the fixed level. Read by Intake only when the organization switches"
    " 'payer prescription rules' on in the Check Studio; until then the fixed checklist runs.",
    clean_value=_scope_value,
)
