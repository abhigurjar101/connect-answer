"""A resupply program: the items a client refills, how often each may be replaced, and how
the contact is asked.

Generic: any business that refills supplies has programs. An item is named by the code
the client orders it under (for a medical supplier, an HCPCS code). Its schedule is a
number of days between two deliveries and the quantity usually sent. A payer's own
schedule for an item is a rule set of the kind `replacement_schedule` (scope: the payer
and the item code), approved by a person in `rules`; when both apply, the later date wins,
so an item is never due earlier than either allows.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

OWNER = "resupply"
"""The module's name, as other modules see it (rule kinds, templates, work items)."""

RecordSource = Literal["person", "legacy"]
ItemRole = Literal["", "mask", "tubing"]
"""What an item is to the contact's equipment: a mask, the tubing, or neither. An
enrolment's primary mask or tubing chooses one item of the role (`domain/primary.py`)."""
ITEM_ROLES: tuple[ItemRole, ...] = ("", "mask", "tubing")

MAX_NAME = 120
MAX_ITEMS = 40
MAX_EVERY_DAYS = 730
MAX_QUANTITY = 999
MAX_ATTEMPTS = 10

_CODE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,19}$")


def clean_code(value: object) -> str:
    code = "".join(str(value or "").split()).upper()
    if not code:
        raise ValidationError("each item needs a code")
    if not _CODE.match(code):
        raise ValidationError(f"{code[:24]} is not a code")
    return code


def clean_name(value: str, what: str = "a name") -> str:
    name = " ".join(value.split())
    if not name:
        raise ValidationError(f"give {what}")
    if len(name) > MAX_NAME:
        raise ValidationError(f"{what} is at most {MAX_NAME} characters")
    return name


def clean_reason(value: str, *, needed: bool, limit: int = 500) -> str:
    reason = " ".join(value.split())
    if needed and not reason:
        raise ValidationError("say why")
    if len(reason) > limit:
        raise ValidationError(f"a reason is at most {limit} characters")
    return reason


def _whole(value: object, what: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{what} is a whole number")
    if not low <= value <= high:
        raise ValidationError(f"{what} is {low} to {high}")
    return value


@dataclass(frozen=True, slots=True)
class ProgramItem:
    code: str
    label: str
    """What the contact is told the item is (a mask cushion, a filter)."""
    every_days: int
    """Days from one delivery to the next that the program allows."""
    quantity: int = 1
    """What is usually sent."""
    max_quantity: int = 1
    """The most a contact may confirm for one cycle."""
    bundle: str = ""
    """Items of a program with the same bundle name share one date (the latest of their
    dates), so they go together: a humidifier and its water chamber. Empty for none."""
    role: ItemRole = ""
    """A mask or the tubing: an enrolment with a primary of the role takes only the item
    its primary names (the contact's current mask), not the role's other items."""


@dataclass(frozen=True, slots=True)
class Program:
    id: UUID
    tenant_id: UUID
    name: str
    items: tuple[ProgramItem, ...]
    created_at: datetime
    updated_at: datetime
    order_type: str = ""
    """A code of orders' `order_type` list for the orders a cycle makes, or empty."""
    lead_days: int = 7
    """How many days before an item's date the contact is first asked."""
    attempts: int = 3
    """How many times the contact is asked before a person is told."""
    attempt_gap_days: int = 2
    """Days between two asks."""
    not_now_days: int = 14
    """How far "not now" moves the date when the contact names no day."""
    requires_policy: bool = False
    """Ask only while the contact has a policy in force (for a medical supplier). Off for a
    business with no insurance."""
    active: bool = True
    created_by: UUID | None = None
    updated_by: UUID | None = None
    source: RecordSource = "person"
    legacy_id: str | None = None

    def item(self, code: str) -> ProgramItem | None:
        return next((i for i in self.items if i.code == code), None)


def check_item(item: ProgramItem) -> ProgramItem:
    code = clean_code(item.code)
    every = _whole(item.every_days, f"the days between deliveries of {code}", 1, MAX_EVERY_DAYS)
    quantity = _whole(item.quantity, f"the quantity of {code}", 1, MAX_QUANTITY)
    most = _whole(item.max_quantity, f"the most of {code}", 1, MAX_QUANTITY)
    if most < quantity:
        raise ValidationError(f"the most of {code} is less than its usual quantity")
    bundle = " ".join(item.bundle.split()).lower()
    if len(bundle) > 40:
        raise ValidationError(f"the bundle of {code} is at most 40 characters")
    return ProgramItem(
        code=code,
        label=clean_name(item.label or code, f"what {code} is"),
        every_days=every,
        quantity=quantity,
        max_quantity=most,
        bundle=bundle,
        role=item_role_of(item.role),
    )


def item_role_of(value: str) -> ItemRole:
    for role in ITEM_ROLES:
        if role == value:
            return role
    raise ValidationError(f"{value[:20]} is not a role of an item (mask or tubing)")


def check_program(program: Program) -> Program:
    """The program cleaned, or a `ValidationError`."""
    items = tuple(check_item(i) for i in program.items)
    if not items:
        raise ValidationError("a program needs at least one item")
    if len(items) > MAX_ITEMS:
        raise ValidationError(f"a program has at most {MAX_ITEMS} items")
    codes = [i.code for i in items]
    if len(set(codes)) != len(codes):
        raise ValidationError("an item is in the program twice")
    for bundle in {i.bundle for i in items if i.bundle}:
        if sum(1 for i in items if i.bundle == bundle) < 2:
            raise ValidationError(f"the bundle {bundle} needs at least two items")
    order_type = "".join(program.order_type.split()).upper()
    if len(order_type) > 40:
        raise ValidationError("the order type is at most 40 characters")
    return Program(
        id=program.id,
        tenant_id=program.tenant_id,
        name=clean_name(program.name),
        items=items,
        created_at=program.created_at,
        updated_at=program.updated_at,
        order_type=order_type,
        lead_days=_whole(program.lead_days, "the days ahead", 0, 60),
        attempts=_whole(program.attempts, "the number of asks", 1, MAX_ATTEMPTS),
        attempt_gap_days=_whole(program.attempt_gap_days, "the days between asks", 1, 30),
        not_now_days=_whole(program.not_now_days, "the days for not now", 1, 180),
        requires_policy=program.requires_policy,
        active=program.active,
        created_by=program.created_by,
        updated_by=program.updated_by,
        source=program.source,
        legacy_id=program.legacy_id,
    )


# ---- a payer's own schedule (a rule set kept by `rules`) ----------------------------------

SCHEDULE_RULES = "replacement_schedule"
SCHEDULE_SCOPE = ("payer_id", "code")
SCHEDULE_RULES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["every_days"],
    "additionalProperties": False,
    "properties": {
        "every_days": {
            "type": "integer",
            "minimum": 1,
            "maximum": MAX_EVERY_DAYS,
            "description": "The fewest days this payer allows between two deliveries.",
        },
        "max_quantity": {
            "type": "integer",
            "minimum": 1,
            "maximum": MAX_QUANTITY,
            "description": "The most this payer pays for in one delivery.",
        },
    },
}


@dataclass(frozen=True, slots=True)
class PayerSchedule:
    """A payer's own schedule for one item, from an approved rule set."""

    every_days: int
    max_quantity: int | None = None
    rule_set_id: UUID | None = None
    version: int = 0


def clean_schedule_rules(body: Mapping[str, Any]) -> dict[str, Any]:
    unknown = set(body) - {"every_days", "max_quantity"}
    if unknown:
        raise ValidationError(f"a replacement schedule has no {sorted(unknown)[0]}")
    cleaned: dict[str, Any] = {
        "every_days": _whole(body.get("every_days"), "the days between deliveries", 1, 730)
    }
    if body.get("max_quantity") is not None:
        cleaned["max_quantity"] = _whole(
            body.get("max_quantity"), "the most in one delivery", 1, MAX_QUANTITY
        )
    return cleaned


def payer_schedule(
    body: Mapping[str, Any], *, rule_set_id: UUID | None = None, version: int = 0
) -> PayerSchedule:
    cleaned = clean_schedule_rules(body)
    return PayerSchedule(
        every_days=int(cleaned["every_days"]),
        max_quantity=cleaned.get("max_quantity"),
        rule_set_id=rule_set_id,
        version=version,
    )


def program_items(items: Sequence[ProgramItem], codes: Sequence[str]) -> tuple[ProgramItem, ...]:
    """The program's items an enrolment takes: all of them when it names none."""
    if not codes:
        return tuple(items)
    wanted = {clean_code(c) for c in codes}
    found = tuple(i for i in items if i.code in wanted)
    missing = wanted - {i.code for i in found}
    if missing:
        raise ValidationError(f"{sorted(missing)[0]} is not an item of the program")
    return found
