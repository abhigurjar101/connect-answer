"""A payer's plans and groups (t_0095).

The payer record and how a document's payer is matched to it are unchanged; a plan or a
group sits beside a payer, named by the payer's id, with no database key joining them.

- A plan has a code, the plan number as a policy writes it, a name, a type (HMO, PPO,
  Medicare Advantage, as the client writes it), the administrator who runs it for the
  payer (a third-party administrator) and its network.
- A group has a code, the group number as a policy writes it, the employer it is for and,
  when known, the plan it is under.

A code is unique per payer and kind. Nothing is deleted: a plan or a group is switched off.
Business data only; no patient data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Literal, get_args
from uuid import UUID

from connect.modules.coverage.domain.payer_class import clean_payer_class
from connect.platform.common.errors import ValidationError

PlanKind = Literal["plan", "group"]
PLAN_KINDS: tuple[PlanKind, ...] = get_args(PlanKind)
PLAN_KIND_LABEL: dict[PlanKind, str] = {"plan": "Plan", "group": "Employer group"}

MAX_CODE = 45
MAX_NAME = 200
MAX_FIELD = 200
MAX_NOTES = 1000
_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._\-/]*$")


@dataclass(frozen=True, slots=True)
class PayerPlan:
    id: UUID
    tenant_id: UUID
    payer_id: str
    kind: PlanKind
    code: str
    created_at: datetime
    updated_at: datetime
    name: str = ""
    plan_id: UUID | None = None
    """For a group: the plan it is under, when known."""
    plan_type: str = ""
    administrator: str = ""
    """Who runs the plan for the payer, such as a third-party administrator."""
    employer: str = ""
    """For a group: the employer it is for."""
    network: str = ""
    notes: str = ""
    active: bool = True
    source: Literal["person", "legacy"] = "person"
    created_by: UUID | None = None
    updated_by: UUID | None = None
    end_date: date | None = None
    """The day the plan or group stops being used (t_0107). Informational."""
    administrator_id: UUID | None = None
    """The plan's administrator as a record (`master.PlanParty`), beside the text."""
    network_id: UUID | None = None
    """The plan's network as a record (`master.PlanParty`), beside the text."""
    payer_class: str = ""
    """The plan's own class (GF1), a code of coverage's `payer_class` list, when it is not
    its payer's (a Medicare Advantage plan of a commercial payer). Empty: the payer's."""


def plan_kind_of(value: object) -> PlanKind:
    for kind in PLAN_KINDS:
        if kind == value:
            return kind
    raise ValidationError("a kind is plan or group")


def _text(value: str, limit: int, what: str) -> str:
    text = " ".join(value.split())
    if len(text) > limit:
        raise ValidationError(f"{what} is at most {limit} characters")
    return text


def clean_plan_code(value: str) -> str:
    code = " ".join(value.split()).upper()
    if not code:
        raise ValidationError("give the plan or group its code, as policies write it")
    if len(code) > MAX_CODE or not _CODE.match(code):
        raise ValidationError(f"a code is up to {MAX_CODE} letters, digits and . _ - /")
    return code


def code_key(value: str) -> str:
    """A policy's plan or group number as it is matched: spaces and case ignored."""
    return "".join(value.split()).upper()


def clean_payer_plan(plan: PayerPlan) -> PayerPlan:
    kind = plan_kind_of(plan.kind)
    if kind == "plan" and plan.plan_id is not None:
        raise ValidationError("only a group is under a plan")
    if kind == "plan" and plan.employer.strip():
        raise ValidationError("an employer is kept on a group")
    return replace(
        plan,
        kind=kind,
        code=clean_plan_code(plan.code),
        name=_text(plan.name, MAX_NAME, "a name"),
        plan_type=_text(plan.plan_type, MAX_FIELD, "a plan type"),
        administrator=_text(plan.administrator, MAX_FIELD, "an administrator"),
        employer=_text(plan.employer, MAX_FIELD, "an employer"),
        network=_text(plan.network, MAX_FIELD, "a network"),
        notes=plan.notes.strip()[:MAX_NOTES],
        payer_class=clean_payer_class(plan.payer_class),
    )


def match_plan(plans: list[PayerPlan], kind: PlanKind, number: str) -> PayerPlan | None:
    """The active plan or group of a payer a policy's number names, or None. Never a guess:
    only the same code (spaces and case ignored)."""
    key = code_key(number)
    if not key:
        return None
    found = [p for p in plans if p.active and p.kind == kind and code_key(p.code) == key]
    return found[0] if len(found) == 1 else None
