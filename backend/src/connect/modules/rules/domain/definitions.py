"""A check's full definition (master prompt v4, section 5): beside what the catalog keeps
(key, name, description, stage, owner, inputs, evidence, dependencies, class and what
carries it out), its output schema, applicability, version, triggers, action, permissions,
time limit, retries, review outcome and escalation.

For a catalog check these are worked out from what carries it out, so they say what the
platform does today; nothing here changes how a check runs. For a custom check they come
from its approved body (wave 3 adds triggers, a time limit, retries and escalation to the
body, each optional).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from connect.modules.rules.domain.catalog import CatalogCheck
from connect.modules.rules.domain.custom import RUNS_ON, triggers_of
from connect.modules.rules.domain.results import RESULTS

CATALOG_VERSION = "2026.12"
"""The catalog's own version: what a run of a built-in check names."""

OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["key", "result"],
    "properties": {
        "key": {"type": "string"},
        "result": {"enum": list(RESULTS)},
        "severity": {"enum": ["information", "warning", "error"]},
        "own": {"type": "string", "description": "The engine's own word for the result."},
        "detail": {"type": "string", "description": "Plain words, never a patient's values."},
    },
}
"""What every check answers, whatever engine runs it."""

SEE = "rules.see"
CHANGE = "rules.change"
APPROVE = "rules.approve"


@dataclass(frozen=True, slots=True)
class Trigger:
    kind: str
    """move (a status move), event, schedule, request (a person asks) or built_in."""
    value: str = ""


@dataclass(frozen=True, slots=True)
class Definition:
    key: str
    name: str
    description: str
    stage: int
    owner: str
    inputs: tuple[str, ...]
    evidence: str
    depends_on: tuple[str, ...]
    klass: str
    output_schema: Mapping[str, Any]
    applicability: str
    version: str
    triggers: tuple[Trigger, ...]
    action: str
    """What a failure does: block (an error stops the move), warn, review (a person
    decides) or suggest (a finding only)."""
    permissions: Mapping[str, str]
    """Who sees, changes and approves it (tenant permissions)."""
    timeout_seconds: int
    retry: int
    review_outcome: str
    escalation: str
    executable: bool


_ACTION: dict[str, str] = {
    "order_check": "block when an error; warn when a warning",
    "scrub": "block the claim when an error; warn when a warning",
    "rx": "review: a person decides",
    "requirement": "review: the order does not qualify until it is met",
    "intake_stage": "review: the order waits at the stage",
    "process": "block: the platform never does otherwise",
    "review": "suggest: a finding for a person, never a stop",
    "library": "suggest: a finding from the knowledge library for a person, never a stop",
    "none": "none: not available yet",
}

_TRIGGERS: dict[str, tuple[Trigger, ...]] = {
    "order_check": (Trigger("move", "done"), Trigger("request")),
    "scrub": (Trigger("event", "claim_ready"), Trigger("request")),
    "rx": (Trigger("event", "document_filed"),),
    "requirement": (Trigger("event", "document_filed"),),
    "intake_stage": (Trigger("event", "intake_stage"),),
    "process": (Trigger("built_in"),),
    "review": (Trigger("schedule", "weekly"), Trigger("request")),
    "library": (Trigger("move", "done"), Trigger("request")),
    "none": (),
}

_APPLIES: dict[str, str] = {
    "order_check": "orders whose order type, payer or item code chooses it; an insurance"
    " check skips a self-pay order",
    "scrub": "every claim, or the claims of one payer",
    "rx": "every order Intake reads",
    "requirement": "orders whose item's qualification rule asks for it",
    "intake_stage": "every order Intake works",
    "process": "every record",
    "review": "the organization's claims and payments",
    "library": "orders checked against the knowledge library's lists, at the level a person set",
    "none": "nothing yet",
}


def catalog_definition(check: CatalogCheck) -> Definition:
    kind = check.impl.kind
    return Definition(
        key=check.key,
        name=check.label,
        description=check.description,
        stage=check.stage,
        owner=check.owner,
        inputs=check.inputs,
        evidence=check.evidence,
        depends_on=check.depends_on,
        klass=check.klass,
        output_schema=OUTPUT_SCHEMA,
        applicability=_APPLIES[kind],
        version=CATALOG_VERSION,
        triggers=_TRIGGERS[kind],
        action=_ACTION[kind],
        permissions={"see": SEE, "change": CHANGE, "approve": APPROVE},
        timeout_seconds=30 if check.impl.available else 0,
        retry=0,
        review_outcome="a fact not known is review, never a pass",
        escalation=(
            "a failing mandatory check stops the move; a conflict in its settings is a"
            " 'Needs you' item for the rule approver"
            if check.mandatory
            else "shown on the order; a conflict is a 'Needs you' item for the rule approver"
        ),
        executable=check.impl.available,
    )


def custom_definition(
    body: Mapping[str, Any], scope: Mapping[str, str], version: int
) -> Definition:
    when = str(body.get("runs_on") or "")
    triggers: list[Trigger] = [Trigger("move", when)] if when in RUNS_ON else []
    for trigger in triggers_of(body):
        if trigger.get("event"):
            triggers.append(Trigger("event", trigger["event"]))
        if trigger.get("schedule"):
            triggers.append(Trigger("schedule", trigger["schedule"]))
    triggers.append(Trigger("request"))
    places = ", ".join(f"{k} {v}" for k, v in scope.items() if k != "check")
    severity = str(body.get("severity") or "warning")
    return Definition(
        key=str(body.get("key")),
        name=str(body.get("label")),
        description=str(body.get("description") or ""),
        stage=int(body.get("stage") or 1),
        owner="rules",
        inputs=(),
        evidence="the fields the check reads",
        depends_on=(),
        klass="custom",
        output_schema=OUTPUT_SCHEMA,
        applicability=f"orders of {places}" if places else "every order",
        version=f"v{version}",
        triggers=tuple(triggers),
        action=("block when on a move" if severity == "error" and when else "warn"),
        permissions={"see": SEE, "change": CHANGE, "approve": APPROVE},
        timeout_seconds=int(body.get("timeout_seconds") or 30),
        retry=int(body.get("retry") or 0),
        review_outcome="a value not known is review, never a pass",
        escalation=(
            "a failure on an event or a schedule is a 'Needs you' item"
            if body.get("escalate")
            else "shown on the order and in the run's results"
        ),
        executable=True,
    )
