"""A client's own intake process: data a person approves, never custom code.

A process is a versioned rule set of the kind `process`, owned by Intake and kept by the
shared `rules` module. Its scope may name a payer and an order type; a process with no
scope is the client's process for every order. With no approved process, the built-in
order of stages and the client's Intake settings apply exactly as before.

A process holds:

- `steps`: the built-in stages from Qualification on, in the client's order, each on or
  off, with an optional autonomy level and time limit. Sorting, reading, finding the
  patient and the order always come first; Review is always on.
- `custom_steps`: the client's own steps before or after a built-in one: a task for a
  person, or a message to the patient sent through the usual sending path.
- `rules`: ordered when/then rows over named facts, with a fixed list of actions.
- `timings`: the client's reminder counts and time limits for the orders in scope.

The model proposes, code decides: evaluating a process calls no model and runs no code
of the client's, only the operators and actions listed here. A fact that is not known
makes its condition false, except `is_unknown`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal, cast, get_args

from connect.modules.coverage.domain.facts import FACTS as ELIGIBILITY_FACTS
from connect.modules.intake.domain.endpoint import (
    ENDPOINT_SCHEMA,
    endpoint_json,
    endpoint_of,
    endpoint_words,
)
from connect.modules.intake.domain.fields import CATALOG as FIELD_CATALOG
from connect.modules.intake.domain.templates import KIND_LABEL as MESSAGE_LABEL
from connect.modules.intake.domain.templates import PatientKind
from connect.modules.intake.domain.workflow import (
    AUTONOMY_LEVELS,
    CHECKS_STAGE,
    OWNER,
    STAGE_LABEL,
    Autonomy,
    Endpoint,
    Settings,
    Stage,
    clean_settings,
    may,
)
from connect.modules.rules.domain.rules import RuleKind
from connect.platform.common.errors import ValidationError

PROCESS_OWNER = "intake"
PROCESS_KIND = "process"
PAYER_ID = "payer_id"
ORDER_TYPE = "order_type"
PROCESS_SCOPE: tuple[str, ...] = (PAYER_ID, ORDER_TYPE)
"""The scope keys of a process, the most telling first. None is required: a process with
no scope is the client's process for every order."""

FIXED_START: tuple[Stage, ...] = ("sort", "read", "patient", "order")
"""Always first, always on, in this order."""
STEP_STAGES: tuple[Stage, ...] = (
    "qualify",
    "documents",
    "eligibility",
    "same_similar",
    "authorization",
    "registration",
    "review",
    "schedule",
    "handover",
)
"""The built-in stages a process orders, in the built-in order."""
AFTER_REVIEW: frozenset[Stage] = frozenset({"schedule", "handover"})
MAX_HOURS = 720
MAX_CUSTOM_STEPS = 30
MAX_RULES = 50
MAX_CONDITIONS = 10
MAX_ACTIONS = 5
MAX_LABEL = 120
MAX_TEXT = 1000
_KEY = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_STATUS_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")

RANK: dict[Autonomy, int] = {"shadow": 0, "suggest": 1, "automatic": 2}
AUTONOMY_LABEL: dict[Autonomy, str] = {
    "shadow": "Shadow",
    "suggest": "Suggest",
    "automatic": "Automatic",
}

# ---- what the engine needs: which step must come before which -------------------------

MUST_FOLLOW: dict[Stage, tuple[tuple[Stage, str], ...]] = {
    "documents": (
        ("qualify", "Missing documents asks the doctor for what Qualification found missing"),
    ),
    "same_similar": (("eligibility", "Same or Similar asks the payer that Eligibility finds"),),
    "authorization": (
        ("eligibility", "Prior authorization is sent to the payer that Eligibility finds"),
    ),
    "registration": (
        ("eligibility", "Registration tells the patient what they owe, from the coverage"),
        ("authorization", "The patient is asked to register and pay after the payer decides"),
    ),
    "review": tuple(
        (stage, "Review checks the finished order")
        for stage in (
            "qualify",
            "documents",
            "eligibility",
            "same_similar",
            "authorization",
            "registration",
        )
    ),
    "schedule": (("review", "A setup is booked only for a reviewed order"),),
    "handover": (
        ("review", "Only a reviewed order is entered in your system"),
        ("schedule", "Hand over is the last step: it finishes the order"),
    ),
}
"""For each step, the steps that must come before it in the client's order, and why. Read
from what the engine does: an order is qualified before the doctor is asked for what is
missing, the payer comes from Eligibility, Review comes after every check, and Hand over
finishes the order."""


# ---- the facts ---------------------------------------------------------------------

FactType = Literal["boolean", "yes_no_unknown", "integer", "text", "text_list", "date"]

Operator = Literal[
    "is",
    "is_not",
    "in",
    "greater_than",
    "less_than",
    "at_least",
    "at_most",
    "is_known",
    "is_unknown",
    "contains",
]
OPERATORS: tuple[Operator, ...] = get_args(Operator)
OPERATOR_LABEL: dict[Operator, str] = {
    "is": "is",
    "is_not": "is not",
    "in": "is one of",
    "greater_than": "is more than",
    "less_than": "is less than",
    "at_least": "is at least",
    "at_most": "is at most",
    "is_known": "is known",
    "is_unknown": "is not known",
    "contains": "contains",
}
NO_VALUE: frozenset[Operator] = frozenset({"is_known", "is_unknown"})
OPERATORS_FOR: dict[FactType, tuple[Operator, ...]] = {
    "boolean": ("is", "is_not", "is_known", "is_unknown"),
    "yes_no_unknown": ("is", "is_not", "in", "is_known", "is_unknown"),
    "integer": (
        "is",
        "is_not",
        "greater_than",
        "less_than",
        "at_least",
        "at_most",
        "is_known",
        "is_unknown",
    ),
    "text": ("is", "is_not", "in", "contains", "is_known", "is_unknown"),
    "text_list": ("contains", "is_known", "is_unknown"),
    "date": ("is_known", "is_unknown"),
}


@dataclass(frozen=True, slots=True)
class FactDef:
    key: str
    type: FactType
    label: str
    values: tuple[str, ...] = ()
    """The values an enumerated fact takes. Empty for any value."""
    known_after: Stage | None = None
    """The step that makes it known. None: known from the start of the order."""


_YNU = ("yes", "no", "unknown")
_CASE_FACTS: tuple[FactDef, ...] = (
    FactDef("order.type", "text", "Order type (the code in your order type list)", (), "order"),
    FactDef("order.new_setup", "boolean", "The order is a new setup", (), "order"),
    FactDef("order.item_codes", "text_list", "Item codes on the order", (), "order"),
    FactDef(
        "order.total_charge_minor",
        "integer",
        "Total charge of the items, in cents, from your fee schedule",
        (),
        "qualify",
    ),
    FactDef("order.self_pay", "boolean", "A person chose that the patient pays", (), "order"),
    FactDef("payer.id", "text", "Payer ID", (), "eligibility"),
    FactDef("payer.type", "text", "Payer type", ("medicare", "other"), "eligibility"),
    # GF1: the class from the client's own `payer_class` list (its values are the client's,
    # so none are fixed here); `payer.type` keeps its two values.
    FactDef(
        "payer.class",
        "text",
        "Payer class (a code of your payer class list, the plan's class first)",
        (),
        "eligibility",
    ),
    FactDef(
        "patient.age_years",
        "integer",
        "The patient's age in whole years on the order date",
        (),
        "patient",
    ),
    FactDef(
        "patient.state",
        "text",
        "The state of the patient's home (two letters, like TX)",
        (),
        "patient",
    ),
    FactDef(
        "patient.county",
        "text",
        "The county of the patient's home (lower case, without the word County)",
        (),
        "patient",
    ),
    FactDef("patient.zip", "text", "The five-digit ZIP code of the patient's home", (), "patient"),
    FactDef("patient.is_new", "boolean", "The patient was created for this order", (), "patient"),
    FactDef("patient.has_phone", "boolean", "The patient has a phone on file", (), "patient"),
    FactDef("patient.has_email", "boolean", "The patient has an email on file", (), "patient"),
    FactDef(
        "patient.consents_text",
        "boolean",
        "The patient agreed to texts",
        (),
        "patient",
    ),
    FactDef(
        "case.confidence",
        "text",
        "The order's confidence",
        ("low", "medium", "high", "confirmed"),
    ),
    FactDef("case.source", "text", "Where the order came from", ("fax", "upload", "parachute")),
    FactDef("case.hours_open", "integer", "Hours since the fax arrived"),
    FactDef("case.hours_in_step", "integer", "Hours in the current step"),
    FactDef("qualification.passed", "boolean", "The order qualified", (), "qualify"),
    FactDef(
        "qualification.missing_count",
        "integer",
        "Things missing to qualify",
        (),
        "qualify",
    ),
    FactDef(
        "documents.requests_sent",
        "integer",
        "Requests sent to the doctor",
        (),
        "documents",
    ),
    FactDef(
        "same_similar.found",
        "boolean",
        "Same or Similar found a similar item",
        (),
        "same_similar",
    ),
    FactDef(
        "authorization.needed",
        "text",
        "Prior authorization needed (from your fee schedule)",
        ("needed", "not_needed", "confirm"),
        "qualify",
    ),
    FactDef(
        "authorization.state",
        "text",
        "Prior authorization state",
        (
            "drafted",
            "submitted",
            "pending",
            "more_info",
            "approved",
            "denied",
            "cancelled",
        ),
        "authorization",
    ),
    FactDef("registration.done", "boolean", "The patient registered", (), "registration"),
)


def _eligibility_values(key: str, kind: str) -> tuple[str, ...]:
    if kind == "yes_no_unknown":
        return _YNU
    if key == "eligibility.decision":
        return ("clear", "unclear", "manual_needed", "manual", "accepted", "not_usable")
    return ()


def _eligibility_type(kind: str) -> FactType:
    for known in get_args(FactType):
        if known == kind:
            return cast(FactType, known)
    return "text"


FACTS: tuple[FactDef, ...] = (
    *_CASE_FACTS,
    *(
        FactDef(
            item.name,
            _eligibility_type(item.type),
            item.meaning.rstrip("."),
            _eligibility_values(item.name, item.type),
            "eligibility",
        )
        for item in ELIGIBILITY_FACTS
    ),
)
"""Every fact a condition may name: what the case and the order already know, and the
eligibility answers `coverage` gives with each check."""
FACT_BY_KEY: dict[str, FactDef] = {fact.key: fact for fact in FACTS}


# ---- the actions -------------------------------------------------------------------

ActionKind = Literal[
    "skip_step",
    "stop_for_person",
    "set_autonomy",
    "set_board_status",
    "assign_to_role",
    "add_task",
    "send_message",
    "set_priority",
    "offer_self_pay",
    "hold_order",
]
ACTION_KINDS: tuple[ActionKind, ...] = get_args(ActionKind)
ACTION_LABEL: dict[ActionKind, str] = {
    "skip_step": "Skip a step",
    "stop_for_person": "Stop for a person",
    "set_autonomy": "Set the autonomy of a step",
    "set_board_status": "Move to a board status",
    "assign_to_role": "Assign to a role",
    "add_task": "Add a task for a person",
    "send_message": "Send a message",
    "set_priority": "Set the priority",
    "offer_self_pay": "Offer that the patient pays",
    "hold_order": "Hold the order",
}
ACTION_NEEDS: dict[ActionKind, tuple[str, ...]] = {
    "skip_step": ("step",),
    "stop_for_person": ("reason", "board_status"),
    "set_autonomy": ("step", "level"),
    "set_board_status": ("board_status",),
    "assign_to_role": ("role",),
    "add_task": ("task",),
    "send_message": ("template", "to"),
    "set_priority": ("priority",),
    "offer_self_pay": (),
    "hold_order": ("reason",),
}
"""What each action takes. `step` defaults to the rule's own step; `board_status` is
optional on `stop_for_person`."""
Moment = Literal["entering", "finished", "waiting_hours"]
MOMENTS: tuple[Moment, ...] = get_args(Moment)
MOMENT_LABEL: dict[Moment, str] = {
    "entering": "on entering",
    "finished": "when it has finished",
    "waiting_hours": "after waiting in it for",
}
Priority = Literal["low", "normal", "high", "urgent"]
PRIORITIES: tuple[Priority, ...] = get_args(Priority)
Audience = Literal["patient"]
AUDIENCES: tuple[Audience, ...] = get_args(Audience)
"""Who a process message goes to. Messages to the doctor's office are sent only by the
Missing documents step for now."""
PROCESS_TEMPLATES: tuple[PatientKind, ...] = (
    "order_received",
    "waiting_on_doctor",
    "new_insurance_card",
)
"""Patient messages a process may send. They carry no link and no setup time, so they
can go at any step; the client's own wording for them applies."""
ROLES: tuple[str, ...] = ("owner", "admin", "member")
CustomKind = Literal["person_task", "message", "browser_agent", "voice_call", "wait"]
CUSTOM_KINDS: tuple[CustomKind, ...] = get_args(CustomKind)
CUSTOM_KIND_LABEL: dict[CustomKind, str] = {
    "person_task": "Task for a person",
    "message": "Message",
    "browser_agent": "Run a browser agent",
    "voice_call": "Voice call",
    "wait": "Wait",
}
BLOCK_KINDS: frozenset[CustomKind] = frozenset({"browser_agent", "voice_call", "wait"})
"""The agent builder's blocks. A browser agent block follows the step's level
(`agent_gate`). For now a voice call block opens a task for a person (Shadow only notes
it); a wait block waits."""
VOICE_PURPOSES: tuple[str, ...] = ("patient_schedule", "payer_benefits", "payer_auth_status")
"""Voice AI's call purposes, by name only (Voice AI owns them, in `domain/calls.py`)."""
VOICE_PURPOSE_LABEL: dict[str, str] = {
    "patient_schedule": "Patient: book the setup",
    "payer_benefits": "Payer: benefits",
    "payer_auth_status": "Payer: authorization status",
}
AGENT_NOTE = "note"
"""Where an agent's output may go besides a case value: a note on the order."""
MAX_MAPPINGS = 20
MAPPABLE_FIELDS: tuple[str, ...] = tuple(spec.name for spec in FIELD_CATALOG)
"""The case values a browser agent block may take inputs from or put outputs into."""
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_AGENT_NAME = re.compile(r"^[a-z][a-z0-9_.]{0,59}$")
Attach = Literal["before", "after"]
ATTACHES: tuple[Attach, ...] = get_args(Attach)

FactValue = str | int | bool | tuple[str, ...] | None


@dataclass(frozen=True, slots=True)
class Condition:
    fact: str
    op: Operator
    value: FactValue = None


@dataclass(frozen=True, slots=True)
class When:
    """Every condition in `all`, and at least one in `any` when it has any."""

    all: tuple[Condition, ...] = ()
    any: tuple[Condition, ...] = ()

    @property
    def empty(self) -> bool:
        return not self.all and not self.any

    def facts(self) -> frozenset[str]:
        return frozenset(c.fact for c in (*self.all, *self.any))


@dataclass(frozen=True, slots=True)
class Action:
    kind: ActionKind
    step: Stage | None = None
    level: Autonomy | None = None
    reason: str = ""
    board_status: str = ""
    role: str = ""
    task: str = ""
    template: str = ""
    to: Audience = "patient"
    priority: Priority | None = None


@dataclass(frozen=True, slots=True)
class ProcessRule:
    key: str
    name: str
    at: Moment
    step: Stage
    then: tuple[Action, ...]
    when: When = field(default_factory=When)
    hours: int | None = None
    """For `waiting_hours`: how long in the step before it fires."""


@dataclass(frozen=True, slots=True)
class CustomStep:
    key: str
    label: str
    kind: CustomKind
    attach: Attach
    stage: Stage
    instructions: str = ""
    role: str = ""
    """For a person task: the role it is for. Empty: anyone."""
    template: str = ""
    to: Audience = "patient"
    when: When = field(default_factory=When)
    time_limit_hours: int | None = None
    agent_id: str = ""
    """For a browser agent block: the agent (any of its versions; the approved one runs)."""
    agent_name: str = ""
    agent_writes: bool = False
    """The agent's "writes data" when the block was made, for the autonomy gate."""
    agent_inputs: tuple[tuple[str, str], ...] = ()
    """Agent input -> the case value it is given."""
    agent_outputs: tuple[tuple[str, str], ...] = ()
    """Agent output -> the case value it fills, or `note`."""
    voice_purpose: str = ""
    """For a voice call block: the purpose's name (Voice AI makes the call)."""
    wait_hours: int | None = None
    """For a wait block: how long the order waits."""


@dataclass(frozen=True, slots=True)
class ProcessStep:
    stage: Stage
    on: bool = True
    autonomy: Autonomy | None = None
    """None: the sub-employee's level from the Intake settings."""
    time_limit_hours: int | None = None


TIMING_KEYS: tuple[str, ...] = (
    "doctor_reminders",
    "doctor_reminder_days",
    "patient_reminders",
    "patient_reminder_days",
    "status_check_hours",
    "sla_hours",
    "eligibility_attempts",
    "confirm_charge_over",
    "auth_check_hours",
    "auth_check_limit",
)
TIMING_LABEL: dict[str, str] = {
    "doctor_reminders": "Reminders to the doctor",
    "doctor_reminder_days": "Days between doctor reminders",
    "patient_reminders": "Reminders to the patient",
    "patient_reminder_days": "Days between patient reminders",
    "status_check_hours": "Hours between status checks",
    "sla_hours": "Time limit for an order, in hours",
    "eligibility_attempts": "Payers to try for eligibility",
    "confirm_charge_over": "Confirm a charge with no authorization flag over, in dollars",
    "auth_check_hours": "Hours between authorization checks",
    "auth_check_limit": "Authorization checks before a person calls",
}


@dataclass(frozen=True, slots=True)
class Process:
    steps: tuple[ProcessStep, ...]
    custom_steps: tuple[CustomStep, ...] = ()
    rules: tuple[ProcessRule, ...] = ()
    timings: Mapping[str, int] = field(default_factory=dict[str, int])
    endpoint: Endpoint | None = None
    """GF15: where the AI stops for orders following this process, the hand-over scope and
    the person's task after it. Used only while the organization's endpoint is switched on
    (`Settings.endpoint_on`); None: the organization's own endpoint, if any."""

    def step(self, stage: Stage) -> ProcessStep | None:
        return next((s for s in self.steps if s.stage == stage), None)

    def custom(self, key: str) -> CustomStep | None:
        return next((c for c in self.custom_steps if c.key == key), None)

    def rule(self, key: str) -> ProcessRule | None:
        return next((r for r in self.rules if r.key == key), None)


BUILT_IN = Process(steps=tuple(ProcessStep(stage) for stage in STEP_STAGES))
"""The built-in process: every step on, in the built-in order, nothing added."""


def default_process(settings: Settings) -> Process:
    """The process an order follows when none is approved: the built-in order, with the
    steps the Intake settings switch off."""
    return Process(
        steps=tuple(ProcessStep(stage, on=settings.switched_on(stage)) for stage in STEP_STAGES)
    )


# ---- reading a body ---------------------------------------------------------------


def _text(value: object, what: str, limit: int, *, required: bool = True) -> str:
    text = " ".join(str(value or "").split())
    if required and not text:
        raise ValidationError(f"{what} is needed")
    if len(text) > limit:
        raise ValidationError(f"{what} can be at most {limit} characters")
    return text


def _key(value: object, what: str) -> str:
    text = str(value or "").strip()
    if not _KEY.match(text):
        raise ValidationError(
            f"{what} is 2 to 40 lower case letters, digits and _, starting with a letter"
        )
    return text


def _stage(value: object, what: str) -> Stage:
    for stage in STEP_STAGES:
        if stage == value:
            return stage
    raise ValidationError(f"{what} must be one of the steps from Qualification on")


def _autonomy(value: object, what: str) -> Autonomy | None:
    if value in (None, ""):
        return None
    for level in AUTONOMY_LEVELS:
        if level == value:
            return level
    raise ValidationError(f"{what} is shadow, suggest or automatic")


def _hours(value: object, what: str) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool) or not isinstance(value, int | str):
        raise ValidationError(f"{what} is a whole number of hours")
    try:
        hours = int(value)
    except ValueError:
        raise ValidationError(f"{what} is a whole number of hours") from None
    if not 1 <= hours <= MAX_HOURS:
        raise ValidationError(f"{what} must be between 1 and {MAX_HOURS} hours")
    return hours


def _mapping(value: object, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValidationError(f"{what} must be an object")
    return cast(dict[str, Any], value)


def _list(value: object, what: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValidationError(f"{what} must be a list")
    return cast(list[Any], value)


def _choice[T: str](value: object, options: Sequence[T], what: str) -> T:
    for option in options:
        if option == value:
            return option
    raise ValidationError(f"{what} must be one of: {', '.join(options)}")


def _fact_value(fact: FactDef, op: Operator, value: object) -> FactValue:
    """The value of a condition, of the type its fact and operator take."""
    if op in NO_VALUE:
        return None
    label = f"the value for '{fact.label}'"
    if op == "in":
        items = tuple(str(v).strip() for v in _list(value, label) if str(v).strip())
        if not items:
            raise ValidationError(f"choose at least one value for '{fact.label}'")
        if fact.values and any(item not in fact.values for item in items):
            raise ValidationError(f"{label} must be among: {', '.join(fact.values)}")
        return items
    if fact.type == "boolean":
        if isinstance(value, bool):
            return value
        text = str(value).strip().casefold()
        if text in ("true", "yes"):
            return True
        if text in ("false", "no"):
            return False
        raise ValidationError(f"{label} is yes or no")
    if fact.type == "integer":
        if isinstance(value, bool):
            raise ValidationError(f"{label} is a whole number")
        try:
            return int(str(value).strip())
        except ValueError:
            raise ValidationError(f"{label} is a whole number") from None
    text = _text(value, label, 200)
    if fact.values and op in ("is", "is_not") and text not in fact.values:
        raise ValidationError(f"{label} must be one of: {', '.join(fact.values)}")
    return text


def _condition(raw: object) -> Condition:
    item = _mapping(raw, "each condition")
    key = str(item.get("fact", "")).strip()
    fact = FACT_BY_KEY.get(key)
    if fact is None:
        raise ValidationError(f"unknown fact: {key or 'none named'}")
    op = _choice(item.get("op"), OPERATORS, f"the operator for '{fact.label}'")
    if op not in OPERATORS_FOR[fact.type]:
        raise ValidationError(f"'{OPERATOR_LABEL[op]}' cannot be used with '{fact.label}'")
    return Condition(key, op, _fact_value(fact, op, item.get("value")))


def _when(raw: object) -> When:
    if raw in (None, {}):
        return When()
    item = _mapping(raw, "the conditions")
    every = tuple(_condition(c) for c in _list(item.get("all"), "all of"))
    some = tuple(_condition(c) for c in _list(item.get("any"), "any of"))
    if len(every) > MAX_CONDITIONS or len(some) > MAX_CONDITIONS:
        raise ValidationError(f"a rule has at most {MAX_CONDITIONS} conditions in each list")
    return When(every, some)


def _action(raw: object, rule_step: Stage, at: Moment) -> Action:
    item = _mapping(raw, "each action")
    kind = _choice(item.get("kind"), ACTION_KINDS, "the action")
    label = ACTION_LABEL[kind]
    if kind in ("skip_step", "set_autonomy") and at == "waiting_hours":
        raise ValidationError(f"'{label}' cannot be done while a step is under way")
    step: Stage | None = None
    if kind in ("skip_step", "set_autonomy"):
        step = _stage(item.get("step") or rule_step, f"the step for '{label}'")
    if kind == "skip_step":
        assert step is not None
        if step == "review":
            raise ValidationError("Review is never skipped")
        if step == "documents":
            raise ValidationError(
                "Missing documents is not skipped on its own: skip Qualification, which skips both"
            )
        if at == "finished" and step == rule_step:
            raise ValidationError("a step that has finished cannot be skipped")
        return Action(kind, step=step)
    if kind == "set_autonomy":
        level = _autonomy(item.get("level"), f"the level for '{label}'")
        if level is None:
            raise ValidationError(f"choose the level for '{label}'")
        return Action(kind, step=step, level=level)
    if kind == "stop_for_person":
        status = str(item.get("board_status") or "").strip()
        if status and not _STATUS_KEY.match(status):
            raise ValidationError("the board status is the key of one of your statuses")
        return Action(
            kind,
            reason=_text(item.get("reason"), "the reason a person sees", MAX_LABEL),
            board_status=status,
        )
    if kind == "set_board_status":
        status = str(item.get("board_status") or "").strip()
        if not _STATUS_KEY.match(status):
            raise ValidationError("choose one of your board statuses")
        return Action(kind, board_status=status)
    if kind == "assign_to_role":
        return Action(kind, role=_choice(item.get("role"), ROLES, "the role"))
    if kind == "add_task":
        return Action(kind, task=_text(item.get("task"), "the task", 200))
    if kind == "send_message":
        return Action(
            kind,
            template=_choice(item.get("template"), PROCESS_TEMPLATES, "the message"),
            to=_audience(item.get("to")),
        )
    if kind == "set_priority":
        return Action(kind, priority=_choice(item.get("priority"), PRIORITIES, "the priority"))
    if kind == "hold_order":
        return Action(kind, reason=_text(item.get("reason"), "why the order is held", 200))
    return Action(kind)


def _audience(value: object) -> Audience:
    if value in (None, "", "patient"):
        return "patient"
    if value == "doctor_office":
        raise ValidationError(
            "messages to the doctor's office are sent only by Missing documents for now"
        )
    raise ValidationError("a process message goes to the patient")


def _rule(raw: object) -> ProcessRule:
    item = _mapping(raw, "each rule")
    key = _key(item.get("key"), "a rule's key")
    name = _text(item.get("name"), "a rule's name", MAX_LABEL)
    at = _choice(item.get("at"), MOMENTS, f"when rule '{name}' fires")
    step = _stage(item.get("step"), f"the step of rule '{name}'")
    hours = _hours(item.get("hours"), f"the hours of rule '{name}'")
    if at == "waiting_hours" and hours is None:
        raise ValidationError(f"say how many hours rule '{name}' waits")
    if at != "waiting_hours":
        hours = None
    actions = _list(item.get("then"), f"what rule '{name}' does")
    if not actions:
        raise ValidationError(f"rule '{name}' needs at least one action")
    if len(actions) > MAX_ACTIONS:
        raise ValidationError(f"a rule does at most {MAX_ACTIONS} things")
    return ProcessRule(
        key=key,
        name=name,
        at=at,
        step=step,
        then=tuple(_action(a, step, at) for a in actions),
        when=_when(item.get("when")),
        hours=hours,
    )


def _custom(raw: object) -> CustomStep:
    item = _mapping(raw, "each custom step")
    key = _key(item.get("key"), "a custom step's key")
    label = _text(item.get("label"), "a custom step's name", MAX_LABEL)
    kind = _choice(item.get("kind"), CUSTOM_KINDS, f"what '{label}' is")
    attach = _choice(item.get("attach"), ATTACHES, f"where '{label}' goes")
    stage = _stage(item.get("stage"), f"the step '{label}' goes next to")
    if attach == "after" and stage == "handover":
        raise ValidationError("nothing runs after Hand over: it finishes the order")
    instructions = _text(item.get("instructions"), "the instructions", MAX_TEXT, required=False)
    role = str(item.get("role") or "").strip()
    template = ""
    if kind in BLOCK_KINDS:
        return _block(item, key, label, kind, attach, stage)
    if kind == "person_task":
        if role:
            role = _choice(role, ROLES, f"the role for '{label}'")
    else:
        role = ""
        template = _choice(item.get("template"), PROCESS_TEMPLATES, f"the message of '{label}'")
    return CustomStep(
        key=key,
        label=label,
        kind=kind,
        attach=attach,
        stage=stage,
        instructions=instructions if kind == "person_task" else "",
        role=role,
        template=template,
        to=_audience(item.get("to")) if kind == "message" else "patient",
        when=_when(item.get("when")),
        time_limit_hours=_hours(item.get("time_limit_hours"), f"the time limit of '{label}'"),
    )


def _pairs(raw: object, what: str) -> list[tuple[str, str]]:
    if raw in (None, ""):
        return []
    found: list[tuple[str, str]] = []
    for entry in _list(raw, what):
        pair = _mapping(entry, what)
        found.append((str(pair.get("name") or "").strip(), str(pair.get("to") or "").strip()))
    if len(found) > MAX_MAPPINGS:
        raise ValidationError(f"{what}: at most {MAX_MAPPINGS}")
    return found


def _block(
    item: Mapping[str, Any],
    key: str,
    label: str,
    kind: CustomKind,
    attach: Attach,
    stage: Stage,
) -> CustomStep:
    """A block of the agent builder: run a browser agent, a voice call, or wait."""
    base = CustomStep(
        key=key,
        label=label,
        kind=kind,
        attach=attach,
        stage=stage,
        instructions=_text(item.get("instructions"), "the instructions", MAX_TEXT, required=False),
        when=_when(item.get("when")),
        time_limit_hours=_hours(item.get("time_limit_hours"), f"the time limit of '{label}'"),
    )
    if kind == "wait":
        hours = _hours(item.get("wait_hours"), f"how long '{label}' waits")
        if hours is None:
            raise ValidationError(f"say how many hours '{label}' waits")
        return replace(base, wait_hours=hours)
    if kind == "voice_call":
        purpose = _choice(item.get("voice_purpose"), VOICE_PURPOSES, f"the call of '{label}'")
        return replace(base, voice_purpose=purpose)
    agent_id = str(item.get("agent_id") or "").strip().lower()
    if not _UUID.match(agent_id):
        raise ValidationError(f"choose the browser agent '{label}' runs")
    name = _text(item.get("agent_name"), f"the agent of '{label}'", MAX_LABEL)
    writes = item.get("agent_writes", False)
    if not isinstance(writes, bool):
        raise ValidationError(f"say whether the agent of '{label}' writes data")
    inputs: list[tuple[str, str]] = []
    for name_in, value in _pairs(item.get("agent_inputs"), f"the inputs of '{label}'"):
        if not _AGENT_NAME.match(name_in):
            raise ValidationError(f"'{name_in[:60]}' is not an input of the agent")
        if value not in MAPPABLE_FIELDS:
            raise ValidationError(f"choose the case value for the input '{name_in}'")
        inputs.append((name_in, value))
    outputs: list[tuple[str, str]] = []
    for name_out, target in _pairs(item.get("agent_outputs"), f"the outputs of '{label}'"):
        if not _AGENT_NAME.match(name_out):
            raise ValidationError(f"'{name_out[:60]}' is not an output of the agent")
        if target != AGENT_NOTE and target not in MAPPABLE_FIELDS:
            raise ValidationError(f"choose where the output '{name_out}' goes")
        outputs.append((name_out, target))
    return replace(
        base,
        agent_id=agent_id,
        agent_name=name,
        agent_writes=writes,
        agent_inputs=tuple(inputs),
        agent_outputs=tuple(outputs),
    )


def _step(raw: object) -> ProcessStep:
    item = _mapping(raw, "each step")
    stage = _stage(item.get("stage"), "each step")
    on = item.get("on", True)
    if not isinstance(on, bool):
        raise ValidationError(f"say whether {STAGE_LABEL[stage]} is on")
    return ProcessStep(
        stage=stage,
        on=on,
        autonomy=_autonomy(item.get("autonomy"), f"the autonomy of {STAGE_LABEL[stage]}"),
        time_limit_hours=_hours(
            item.get("time_limit_hours"), f"the time limit of {STAGE_LABEL[stage]}"
        ),
    )


def _timings(raw: object) -> dict[str, int]:
    if raw in (None, {}):
        return {}
    item = _mapping(raw, "the timings")
    found: dict[str, int] = {}
    for key, value in item.items():
        if key not in TIMING_KEYS:
            raise ValidationError(f"unknown timing: {key}")
        if value in (None, ""):
            continue
        if isinstance(value, bool) or not isinstance(value, int | str):
            raise ValidationError(f"{TIMING_LABEL[key]} is a whole number")
        try:
            found[key] = int(value)
        except ValueError:
            raise ValidationError(f"{TIMING_LABEL[key]} is a whole number") from None
    # The same ranges as the Intake settings, with the same words.
    clean_settings(replace(Settings(), **found))
    return found


def process_of(body: Mapping[str, Any]) -> Process:
    """The process a body holds. A part that does not read is refused, with what to fix."""
    steps = tuple(_step(s) for s in _list(body.get("steps"), "the steps"))
    custom = tuple(_custom(c) for c in _list(body.get("custom_steps"), "the custom steps"))
    rules = tuple(_rule(r) for r in _list(body.get("rules"), "the rules"))
    raw_endpoint = body.get("endpoint")
    endpoint = endpoint_of(raw_endpoint) if raw_endpoint not in (None, {}) else None
    process = Process(steps, custom, rules, _timings(body.get("timings")), endpoint)
    check_process(process)
    return process


def check_process(process: Process) -> None:
    """Refuse a process the engine could not run safely."""
    stages: list[Stage] = [step.stage for step in process.steps]
    missing: list[Stage] = [stage for stage in STEP_STAGES if stage not in stages]
    if missing:
        raise ValidationError(f"the steps must list {STAGE_LABEL[missing[0]]}")
    if len(stages) != len(set(stages)):
        raise ValidationError("each step is listed once")
    at = {stage: index for index, stage in enumerate(stages)}
    for stage, needs in MUST_FOLLOW.items():
        for before, why in needs:
            if at[before] > at[stage]:
                raise ValidationError(
                    f"{STAGE_LABEL[stage]} must come after {STAGE_LABEL[before]}: {why}."
                )
    if at["documents"] != at["qualify"] + 1:
        raise ValidationError(
            "Missing documents must come straight after Qualification: Qualification hands "
            "the doctor's request to it."
        )
    by_stage = {step.stage: step for step in process.steps}
    if not by_stage["review"].on:
        raise ValidationError("Review is always on: a person checks any order not passed")
    if by_stage["documents"].on != by_stage["qualify"].on:
        raise ValidationError(
            "Missing documents goes with Qualification: switch both on or both off"
        )
    if len(process.custom_steps) > MAX_CUSTOM_STEPS:
        raise ValidationError(f"a process has at most {MAX_CUSTOM_STEPS} custom steps")
    if len(process.rules) > MAX_RULES:
        raise ValidationError(f"a process has at most {MAX_RULES} rules")
    keys = [c.key for c in process.custom_steps]
    if len(keys) != len(set(keys)):
        raise ValidationError("each custom step needs its own key")
    rule_keys = [r.key for r in process.rules]
    if len(rule_keys) != len(set(rule_keys)):
        raise ValidationError("each rule needs its own key")


def clean_process(body: Mapping[str, Any]) -> Mapping[str, Any]:
    """The rules module's check of a body: the body cleaned, or a `ValidationError`."""
    return process_body(process_of(body))


def process_warnings(process: Process) -> list[str]:
    """What a person should know before approving. Shown beside the errors; never refused."""
    said: list[str] = []
    by_stage = {step.stage: step for step in process.steps}
    if process.endpoint is not None:
        end = process.endpoint
        said.append(
            f"{endpoint_words(end)} This applies only while your organization's workflow "
            "endpoint is switched on (Intake > Settings > Where the AI stops)."
        )
        if end.stop_after in by_stage and not by_stage[end.stop_after].on:
            said.append(
                f"{STAGE_LABEL[end.stop_after]} is off: orders stop after the last step "
                "before it that runs."
            )
    if not by_stage["qualify"].on:
        said.append(
            "Qualification is off: no order is checked against your qualification rules, and "
            "the doctor is never asked for missing documents."
        )
    if not by_stage["eligibility"].on:
        said.append(
            "Eligibility is off: coverage is never checked, so Prior authorization and the "
            "patient's share have no payer to use."
        )
    for step in process.steps:
        if step.autonomy == "shadow" and step.on:
            said.append(
                f"{STAGE_LABEL[step.stage]} is at Shadow: every order stops at that step "
                "without doing it."
            )
        if step.autonomy == "automatic" and step.on:
            said.append(
                f"{STAGE_LABEL[step.stage]} asks for Automatic: it is used only up to the highest "
                "level your Intake settings let a process set, and never for a team member at "
                "Shadow."
            )
    for rule in process.rules:
        if not by_stage[rule.step].on:
            said.append(f"Rule '{rule.name}' never fires: {STAGE_LABEL[rule.step]} is off.")
        for action in rule.then:
            if action.kind == "set_autonomy" and action.level == "automatic":
                said.append(
                    f"Rule '{rule.name}' asks for Automatic: it is used only up to the highest "
                    "level your Intake settings let a process set."
                )
            if action.kind in ("set_board_status", "stop_for_person") and action.board_status:
                said.append(
                    f"Rule '{rule.name}' moves orders to the board status "
                    f"'{action.board_status}'. If it is not one of your statuses, the order "
                    "stays in its usual column."
                )
    for custom in process.custom_steps:
        if not by_stage[custom.stage].on:
            said.append(
                f"Custom step '{custom.label}' never runs: {STAGE_LABEL[custom.stage]} is off."
            )
        elif custom.kind == "browser_agent":
            said.append(
                f"'{custom.label}' follows the step's level: at Shadow it only records what it "
                "would have done, at Suggest it waits for a person to press Run, and at "
                "Automatic it runs by itself only when the agent's current version is "
                "approved and switched on (otherwise it waits for a person, with the reason)."
            )
        elif custom.kind == "voice_call":
            said.append(
                f"'{custom.label}' opens a task for a person for now: making voice calls "
                "from a process step is not switched on yet. At Shadow it is only noted."
            )
    return said


# ---- writing a body ----------------------------------------------------------------


def _value_json(value: FactValue) -> object:
    if isinstance(value, tuple):
        return list(value)
    return value


def _when_json(when: When) -> dict[str, Any]:
    def one(c: Condition) -> dict[str, Any]:
        found: dict[str, Any] = {"fact": c.fact, "op": c.op}
        if c.op not in NO_VALUE:
            found["value"] = _value_json(c.value)
        return found

    return {"all": [one(c) for c in when.all], "any": [one(c) for c in when.any]}


def _action_json(action: Action) -> dict[str, Any]:
    found: dict[str, Any] = {"kind": action.kind}
    for name in ACTION_NEEDS[action.kind]:
        value = getattr(action, name)
        if value not in (None, ""):
            found[name] = value
    return found


def _block_json(custom: CustomStep) -> dict[str, Any]:
    """A block's own fields. Other custom steps keep the shape they had."""
    if custom.kind == "wait":
        return {"wait_hours": custom.wait_hours}
    if custom.kind == "voice_call":
        return {"voice_purpose": custom.voice_purpose}
    if custom.kind == "browser_agent":
        return {
            "agent_id": custom.agent_id,
            "agent_name": custom.agent_name,
            "agent_writes": custom.agent_writes,
            "agent_inputs": [{"name": n, "to": t} for n, t in custom.agent_inputs],
            "agent_outputs": [{"name": n, "to": t} for n, t in custom.agent_outputs],
        }
    return {}


def process_body(process: Process) -> dict[str, Any]:
    """A process as the body of its rule set: plain JSON, in a fixed shape."""
    return {
        "steps": [
            {
                "stage": s.stage,
                "on": s.on,
                "autonomy": s.autonomy,
                "time_limit_hours": s.time_limit_hours,
            }
            for s in process.steps
        ],
        "custom_steps": [
            {
                "key": c.key,
                "label": c.label,
                "kind": c.kind,
                "attach": c.attach,
                "stage": c.stage,
                "instructions": c.instructions,
                "role": c.role,
                "template": c.template,
                "to": c.to,
                "when": _when_json(c.when),
                "time_limit_hours": c.time_limit_hours,
                **_block_json(c),
            }
            for c in process.custom_steps
        ],
        "rules": [
            {
                "key": r.key,
                "name": r.name,
                "at": r.at,
                "step": r.step,
                "hours": r.hours,
                "when": _when_json(r.when),
                "then": [_action_json(a) for a in r.then],
            }
            for r in process.rules
        ],
        "timings": dict(sorted(process.timings.items())),
        # GF15: written only when the process names an endpoint, so every other body reads
        # exactly as before.
        **({"endpoint": endpoint_json(process.endpoint)} if process.endpoint else {}),
    }


_CONDITION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["fact", "op"],
    "properties": {
        "fact": {"type": "string", "enum": [fact.key for fact in FACTS]},
        "op": {"type": "string", "enum": list(OPERATORS)},
        "value": {},
    },
}
_WHEN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "all": {"type": "array", "items": _CONDITION_SCHEMA, "maxItems": MAX_CONDITIONS},
        "any": {"type": "array", "items": _CONDITION_SCHEMA, "maxItems": MAX_CONDITIONS},
    },
}
_HOURS_SCHEMA: dict[str, Any] = {
    "type": ["integer", "null"],
    "minimum": 1,
    "maximum": MAX_HOURS,
}
PROCESS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["steps"],
    "properties": {
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["stage"],
                "properties": {
                    "stage": {"type": "string", "enum": list(STEP_STAGES)},
                    "on": {"type": "boolean"},
                    "autonomy": {"type": ["string", "null"], "enum": [*AUTONOMY_LEVELS, None]},
                    "time_limit_hours": _HOURS_SCHEMA,
                },
            },
        },
        "custom_steps": {
            "type": "array",
            "maxItems": MAX_CUSTOM_STEPS,
            "items": {
                "type": "object",
                "required": ["key", "label", "kind", "attach", "stage"],
                "properties": {
                    "key": {"type": "string", "pattern": _KEY.pattern},
                    "label": {"type": "string", "maxLength": MAX_LABEL},
                    "kind": {"type": "string", "enum": list(CUSTOM_KINDS)},
                    "attach": {"type": "string", "enum": list(ATTACHES)},
                    "stage": {"type": "string", "enum": list(STEP_STAGES)},
                    "instructions": {"type": "string", "maxLength": MAX_TEXT},
                    "role": {"type": "string", "enum": ["", *ROLES]},
                    "template": {"type": "string", "enum": ["", *PROCESS_TEMPLATES]},
                    "to": {"type": "string", "enum": list(AUDIENCES)},
                    "when": _WHEN_SCHEMA,
                    "time_limit_hours": _HOURS_SCHEMA,
                    "agent_id": {"type": "string"},
                    "agent_name": {"type": "string", "maxLength": MAX_LABEL},
                    "agent_writes": {"type": "boolean"},
                    "agent_inputs": {"type": "array", "maxItems": MAX_MAPPINGS},
                    "agent_outputs": {"type": "array", "maxItems": MAX_MAPPINGS},
                    "voice_purpose": {"type": "string", "enum": ["", *VOICE_PURPOSES]},
                    "wait_hours": _HOURS_SCHEMA,
                },
            },
        },
        "rules": {
            "type": "array",
            "maxItems": MAX_RULES,
            "items": {
                "type": "object",
                "required": ["key", "name", "at", "step", "then"],
                "properties": {
                    "key": {"type": "string", "pattern": _KEY.pattern},
                    "name": {"type": "string", "maxLength": MAX_LABEL},
                    "at": {"type": "string", "enum": list(MOMENTS)},
                    "step": {"type": "string", "enum": list(STEP_STAGES)},
                    "hours": _HOURS_SCHEMA,
                    "when": _WHEN_SCHEMA,
                    "then": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": MAX_ACTIONS,
                        "items": {
                            "type": "object",
                            "required": ["kind"],
                            "properties": {
                                "kind": {"type": "string", "enum": list(ACTION_KINDS)},
                                "step": {"type": "string", "enum": list(STEP_STAGES)},
                                "level": {"type": "string", "enum": list(AUTONOMY_LEVELS)},
                                "reason": {"type": "string", "maxLength": 200},
                                "board_status": {"type": "string"},
                                "role": {"type": "string", "enum": list(ROLES)},
                                "task": {"type": "string", "maxLength": 200},
                                "template": {"type": "string", "enum": list(PROCESS_TEMPLATES)},
                                "to": {"type": "string", "enum": list(AUDIENCES)},
                                "priority": {"type": "string", "enum": list(PRIORITIES)},
                            },
                        },
                    },
                },
            },
        },
        "timings": {
            "type": "object",
            "properties": {key: {"type": "integer"} for key in TIMING_KEYS},
            "additionalProperties": False,
        },
        "endpoint": ENDPOINT_SCHEMA,
    },
}


# ---- evaluating -------------------------------------------------------------------


def _known(fact: str, facts: Mapping[str, FactValue]) -> bool:
    value = facts.get(fact)
    if value is None:
        return False
    definition = FACT_BY_KEY.get(fact)
    return not (
        definition is not None and definition.type == "yes_no_unknown" and value == "unknown"
    )


def _number(value: FactValue) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def holds(condition: Condition, facts: Mapping[str, FactValue]) -> bool:
    """Whether a condition holds. A fact that is not known makes it false, except for
    `is_unknown`."""
    known = _known(condition.fact, facts)
    if condition.op == "is_unknown":
        return not known
    if condition.op == "is_known":
        return known
    if not known:
        return False
    value = facts[condition.fact]
    wanted = condition.value
    if condition.op == "is":
        return value == wanted
    if condition.op == "is_not":
        return value != wanted
    if condition.op == "in":
        return isinstance(wanted, tuple) and str(value) in wanted
    if condition.op == "contains":
        if isinstance(value, tuple):
            return str(wanted) in value
        return str(wanted).casefold() in str(value).casefold()
    have, limit = _number(value), _number(wanted)
    if have is None or limit is None:
        return False
    if condition.op == "greater_than":
        return have > limit
    if condition.op == "less_than":
        return have < limit
    if condition.op == "at_least":
        return have >= limit
    return have <= limit


def when_holds(when: When, facts: Mapping[str, FactValue]) -> bool:
    if not all(holds(c, facts) for c in when.all):
        return False
    return not when.any or any(holds(c, facts) for c in when.any)


def fired_mark(rule: ProcessRule, stage: Stage) -> str:
    """The case mark that a rule fired for a step: each fires once for a case."""
    return f"process:fired:{rule.key}:{stage}:{rule.at}"


SKIP = "process:skip:"
"""Mark `process:skip:<stage>`: a rule said to skip that step for this case."""
LEVEL = "process:level:"
"""Mark `process:level:<stage>:<level>`: a rule set the step's autonomy for this case."""
SELF_PAY = "process:self_pay"
"""Mark: a rule said to offer that the patient pays after a denial."""
CUSTOM_DONE = "process:custom:"
"""Mark `process:custom:<key>`: a custom step is done or was skipped by a person."""
AGENT_GO = "process:agent_go:"
"""Mark `process:agent_go:<key>`: a person pressed Run on a browser agent block."""
AGENT_RUN = "Run"
"""The choice on a browser agent block's "Needs you" item that runs the agent."""
OVER_TIME = "process:over_time:"
"""Mark `process:over_time:<stage or custom key>`: the time limit was passed and said."""


@dataclass(frozen=True, slots=True)
class Fired:
    rule: ProcessRule
    action: Action


def fire(
    process: Process,
    moment: Moment,
    stage: Stage,
    facts: Mapping[str, FactValue],
    marks: frozenset[str],
    *,
    hours: int | None = None,
) -> list[Fired]:
    """The actions of the rules that fire now, in the process's order. A rule fires once
    for a case and step."""
    found: list[Fired] = []
    for rule in process.rules:
        if rule.at != moment or rule.step != stage:
            continue
        if moment == "waiting_hours" and (
            hours is None or rule.hours is None or hours < rule.hours
        ):
            continue
        if fired_mark(rule, stage) in marks:
            continue
        if not when_holds(rule.when, facts):
            continue
        found.extend(Fired(rule, action) for action in rule.then)
    return found


# ---- the order and the levels a case runs with ----------------------------------------


@dataclass(frozen=True, slots=True)
class Applied:
    """The process a case follows: an approved version, or the built-in one."""

    process: Process
    rule_set_id: str = ""
    """The rule set's id, as text. Empty for the built-in process."""
    version: int = 0
    name: str = ""

    @property
    def built_in(self) -> bool:
        return not self.rule_set_id

    def words(self) -> str:
        """How an activity line names it: "your process 'Resupply' (version 3)"."""
        if self.built_in:
            return "the built-in process"
        name = f" '{self.name}'" if self.name else ""
        return f"your process{name} (version {self.version})"


def stage_order(process: Process) -> tuple[Stage, ...]:
    """The stages a case following this process runs through. GF11: the Configured checks
    stage is not a step a process orders; it comes just before Review wherever Review is,
    and runs only when the organization switched it on (`Settings.runs`)."""
    steps: list[Stage] = []
    for step in process.steps:
        if step.stage == "review":
            steps.append(CHECKS_STAGE)
        steps.append(step.stage)
    return (*FIXED_START, *steps, "done")


def effective_level(base: Autonomy, asked: Autonomy | None, ceiling: Autonomy) -> Autonomy:
    """The level a step runs at. A process may make a step stricter than the team member's
    level in the Intake settings. It may raise it only up to the highest level the
    settings let a process set, and never for a team member at Shadow: Shadow never
    writes outside."""
    if asked is None or base == "shadow":
        return base
    if RANK[asked] <= RANK[base]:
        return asked
    allowed = asked if RANK[asked] <= RANK[ceiling] else ceiling
    return allowed if RANK[allowed] > RANK[base] else base


def asked_level(process: Process, stage: Stage, marks: frozenset[str]) -> Autonomy | None:
    """The level a process asks for a step: a rule's for this case, else the step's own."""
    prefix = f"{LEVEL}{stage}:"
    for mark in sorted(marks):
        if mark.startswith(prefix):
            return _autonomy(mark.removeprefix(prefix), "the level")
    step = process.step(stage)
    return step.autonomy if step is not None else None


def effective_settings(
    base: Settings, applied: Applied | None, stage: Stage, marks: frozenset[str]
) -> Settings:
    """The Intake settings a case runs with at a stage. With no approved process they are
    the client's settings, unchanged."""
    if applied is None:
        return base
    process = applied.process
    off = frozenset(step.stage for step in process.steps if not step.on) | frozenset(
        mark.removeprefix(SKIP) for mark in marks if mark.startswith(SKIP)
    )
    if "qualify" in off:
        # Missing documents asks for what Qualification found missing: it goes with it.
        off |= {"documents"}
    autonomy = dict(base.autonomy)
    if stage in OWNER and stage not in (*FIXED_START, "done"):
        owner = OWNER[stage]
        autonomy[owner] = effective_level(
            base.level(owner), asked_level(process, stage, marks), base.process_ceiling
        )
    return replace(
        base,
        order=stage_order(process),
        off=cast(frozenset[Stage], off - {"review"}),
        autonomy=autonomy,
        self_pay_allowed=base.self_pay_allowed or SELF_PAY in marks,
        # GF15: the process's own endpoint replaces the organization's; it is in force only
        # while the organization's switch (`endpoint_on`) is on.
        endpoint=process.endpoint if process.endpoint is not None else base.endpoint,
        **dict(process.timings),
    )


def time_limit(applied: Applied | None, stage: Stage, custom: str = "") -> int | None:
    """The hours a case may spend in a step (or the custom step it waits at)."""
    if applied is None:
        return None
    if custom:
        found = applied.process.custom(custom)
        return found.time_limit_hours if found is not None else None
    step = applied.process.step(stage)
    return step.time_limit_hours if step is not None else None


def pending_custom(
    applied: Applied | None,
    settings: Settings,
    stage: Stage,
    facts: Mapping[str, FactValue],
    marks: frozenset[str],
) -> CustomStep | None:
    """The next custom step to do before `stage` runs: one attached after a step that comes
    before it (a step the order passed without stopping in, such as Missing documents for
    an order that qualified, counts as passed), then one attached before it. A custom step
    whose step is off or skipped, whose conditions do not hold, or that is done, is not
    done."""
    if applied is None or stage not in STEP_STAGES:
        return None
    order = settings.order
    earlier = set(order[: order.index(stage)])
    candidates: list[CustomStep] = [
        c
        for c in applied.process.custom_steps
        if c.attach == "after" and c.stage in earlier and settings.runs(c.stage)
    ]
    if settings.runs(stage):
        candidates.extend(
            c for c in applied.process.custom_steps if c.attach == "before" and c.stage == stage
        )
    for custom in candidates:
        if f"{CUSTOM_DONE}{custom.key}" in marks:
            continue
        if not custom.when.empty and not when_holds(custom.when, facts):
            continue
        return custom
    return None


def uses_facts(applied: Applied | None) -> bool:
    """Whether evaluating the process reads any fact, so the facts are gathered only then."""
    if applied is None:
        return False
    process = applied.process
    return bool(process.rules) or any(not c.when.empty for c in process.custom_steps)


# ---- plain words -------------------------------------------------------------------


def _value_words(fact: FactDef | None, value: FactValue) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, tuple):
        return " or ".join(value)
    if isinstance(value, int) and fact is not None and fact.key.endswith("_minor"):
        return f"${value / 100:,.2f}"
    return str(value)


def condition_words(condition: Condition) -> str:
    fact = FACT_BY_KEY.get(condition.fact)
    label = fact.label if fact else condition.fact
    words = f"{label[:1].lower()}{label[1:]} {OPERATOR_LABEL[condition.op]}"
    if condition.op in NO_VALUE:
        return words
    return f"{words} {_value_words(fact, condition.value)}"


def when_words(when: When) -> str:
    parts: list[str] = []
    if when.all:
        parts.append(" and ".join(condition_words(c) for c in when.all))
    if when.any:
        parts.append("at least one of: " + "; ".join(condition_words(c) for c in when.any))
    return ", and ".join(parts)


def action_words(action: Action, rule_step: Stage) -> str:
    step = STAGE_LABEL[action.step or rule_step]
    if action.kind == "skip_step":
        return f"skip {step}"
    if action.kind == "stop_for_person":
        board = f" (board: {action.board_status})" if action.board_status else ""
        return f'stop for a person: "{action.reason}"{board}'
    if action.kind == "set_autonomy":
        level = AUTONOMY_LABEL[action.level] if action.level else "the usual level"
        return f"run {step} at {level}"
    if action.kind == "set_board_status":
        return f"move the order to the board status '{action.board_status}'"
    if action.kind == "assign_to_role":
        return f"assign the order to the {action.role} role"
    if action.kind == "add_task":
        return f'add a task: "{action.task}"'
    if action.kind == "send_message":
        label = MESSAGE_LABEL.get(cast(PatientKind, action.template), action.template)
        return f'send the patient "{label}"'
    if action.kind == "set_priority":
        return f"set the priority to {action.priority}"
    if action.kind == "offer_self_pay":
        return 'offer "The patient pays" if the payer denies the authorization'
    return f'hold the order: "{action.reason}"'


def _listed(words: Sequence[str]) -> str:
    if len(words) <= 1:
        return "".join(words)
    return f"{', '.join(words[:-1])} and {words[-1]}"


def _custom_words(custom: CustomStep) -> str:
    where = f"{'Before' if custom.attach == 'before' else 'After'} {STAGE_LABEL[custom.stage]}"
    if custom.kind == "person_task":
        who = f"someone with the {custom.role} role" if custom.role else "a person"
        what = f'{who} does "{custom.label}", and the order waits until it is done or skipped'
    elif custom.kind in BLOCK_KINDS:
        what = block_words(custom)
    else:
        label = MESSAGE_LABEL.get(cast(PatientKind, custom.template), custom.template)
        what = f'the patient is sent "{label}" ("{custom.label}")'
    if not custom.when.empty:
        what += f", only when {when_words(custom.when)}"
    if custom.time_limit_hours:
        what += f"; a person is told after {custom.time_limit_hours} hours"
    return f"{where}: {what}."


def block_words(custom: CustomStep) -> str:
    """What a block does, in plain words."""
    if custom.kind == "wait":
        hours = custom.wait_hours or 0
        return f'the order waits {hours} hour{"s" if hours != 1 else ""} ("{custom.label}")'
    if custom.kind == "voice_call":
        purpose = VOICE_PURPOSE_LABEL.get(custom.voice_purpose, custom.voice_purpose)
        return f'the voice call "{purpose}" is made ("{custom.label}")'
    words = f'the browser agent "{custom.agent_name}" runs ("{custom.label}")'
    if custom.agent_inputs:
        words += ", given " + ", ".join(f"{t} as {n}" for n, t in custom.agent_inputs)
    if custom.agent_outputs:
        words += ", putting " + ", ".join(
            f"{n} into {'a note' if t == AGENT_NOTE else t}" for n, t in custom.agent_outputs
        )
    return words


def would_words(custom: CustomStep) -> str:
    """What trying a process on a past order says a block would do. Nothing is run."""
    if custom.kind == "browser_agent":
        return f"would run agent {custom.agent_name} (custom step '{custom.label}')"
    if custom.kind == "voice_call":
        purpose = VOICE_PURPOSE_LABEL.get(custom.voice_purpose, custom.voice_purpose)
        return f"would make the voice call \"{purpose}\" (custom step '{custom.label}')"
    hours = custom.wait_hours or 0
    return f"would wait {hours} hour{'s' if hours != 1 else ''} (custom step '{custom.label}')"


# ---- a browser agent block and the step's level ---------------------------------------


@dataclass(frozen=True, slots=True)
class AgentStanding:
    """A browser agent as a block sees it: its approved version, if any, and whether that
    version is switched on. Agents are data with versions; only an approved one runs."""

    approved: int | None = None
    enabled: bool = False
    forbidden: str = ""
    """Why the website's own terms forbid a robot running by itself, in a few words. Not
    empty: the block never runs by itself, a person presses Run."""


AgentGate = Literal["record", "ask", "run"]
AGENT_SHADOW = "Shadow: records only"
AGENT_ASK = "Waits for a person to press Run"


@dataclass(frozen=True, slots=True)
class AgentDecision:
    gate: AgentGate
    words: str
    """What happens, in a few plain words, as the process editor shows it."""
    reason: str = ""
    """Why a block at Automatic waits for a person instead. Empty otherwise."""


def agent_gate(level: Autonomy, standing: AgentStanding | None) -> AgentDecision:
    """What a browser agent block does at this level (owner decision, 1 Dec 2026), through
    `may` like any outside effect. Shadow never runs it and only records what it would have
    done. Suggest waits for a person to press Run. Automatic runs it alone, but only its
    approved, switched-on version; otherwise it waits for a person, with the reason.
    `standing` None: browser agents are not set up where the order runs."""
    permission = may(level, "browser_agent")
    if permission == "stop":
        return AgentDecision("record", AGENT_SHADOW)
    if permission == "ask":
        return AgentDecision("ask", AGENT_ASK)
    if standing is None:
        reason = "browser agents are not switched on here"
    elif standing.approved is None:
        reason = "no version of this agent is approved"
    elif not standing.enabled:
        reason = f"the approved version {standing.approved} is switched off"
    elif standing.forbidden:
        reason = standing.forbidden
    else:
        return AgentDecision("run", f"Runs by itself (approved v{standing.approved})")
    return AgentDecision("ask", f"{AGENT_ASK}: {reason}", reason)


def plain_words(process: Process) -> list[str]:
    """The process as numbered plain sentences, for a person to read before approving."""
    lines: list[str] = [
        "Every order is sorted, read, matched to its patient and given its order first."
    ]
    for step in process.steps:
        label = STAGE_LABEL[step.stage]
        for custom in process.custom_steps:
            if custom.stage == step.stage and custom.attach == "before":
                lines.append(_custom_words(custom))
        if not step.on:
            lines.append(f"{label} is switched off.")
            continue
        sentence = label
        if step.autonomy is not None:
            sentence += f" runs at {AUTONOMY_LABEL[step.autonomy]}"
        else:
            sentence += " runs at the team member's level in your Intake settings"
        if step.time_limit_hours:
            sentence += f"; a person is told if it takes over {step.time_limit_hours} hours"
        if step.stage == "review":
            sentence += ". An order with a gap, a step done by hand or less than high "
            sentence += "confidence always waits for a person"
        lines.append(f"{sentence}.")
        for custom in process.custom_steps:
            if custom.stage == step.stage and custom.attach == "after":
                lines.append(_custom_words(custom))
    for rule in process.rules:
        moment = MOMENT_LABEL[rule.at]
        at = f"{moment} {STAGE_LABEL[rule.step]}"
        if rule.at == "waiting_hours":
            at = f"after {rule.hours} hours in {STAGE_LABEL[rule.step]}"
        condition = f" when {when_words(rule.when)}" if not rule.when.empty else ""
        actions = _listed([action_words(a, rule.step) for a in rule.then])
        lines.append(f"Rule '{rule.name}': {at}{condition}, {actions}.")
    if process.timings:
        parts = [f"{TIMING_LABEL[key].lower()} {value}" for key, value in process.timings.items()]
        lines.append(f"For these orders: {_listed(parts)}, instead of your Intake settings.")
    lines.append("A denial always goes to a person. Shadow never writes outside.")
    return [f"{number}. {line}" for number, line in enumerate(lines, start=1)]


# ---- templates ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ProcessTemplate:
    key: str
    name: str
    description: str
    body: Mapping[str, Any]


def _steps_json(off: Iterable[Stage] = ()) -> list[dict[str, Any]]:
    skipped = set(off)
    return [
        {"stage": stage, "on": stage not in skipped, "autonomy": None, "time_limit_hours": None}
        for stage in STEP_STAGES
    ]


TEMPLATES: tuple[ProcessTemplate, ...] = (
    ProcessTemplate(
        "standard",
        "Standard DME intake",
        "Today's behaviour exactly: every step on, in the built-in order, at your team's levels.",
        {"steps": _steps_json(), "custom_steps": [], "rules": [], "timings": {}},
    ),
    ProcessTemplate(
        "resupply_fast_track",
        "Resupply fast track",
        "Resupply orders skip the setup visit, returning patients skip registration, and the "
        "doctor is reminded sooner.",
        {
            "steps": _steps_json(),
            "custom_steps": [],
            "rules": [
                {
                    "key": "resupply_no_setup",
                    "name": "Resupply: no setup visit",
                    "at": "entering",
                    "step": "schedule",
                    "when": {"all": [{"fact": "order.new_setup", "op": "is", "value": False}]},
                    "then": [{"kind": "skip_step", "step": "schedule"}],
                },
                {
                    "key": "returning_patient",
                    "name": "Returning patients skip registration",
                    "at": "entering",
                    "step": "registration",
                    "when": {
                        "all": [
                            {"fact": "order.new_setup", "op": "is", "value": False},
                            {"fact": "patient.is_new", "op": "is", "value": False},
                        ]
                    },
                    "then": [{"kind": "skip_step", "step": "registration"}],
                },
            ],
            "timings": {"doctor_reminder_days": 2},
        },
    ),
    ProcessTemplate(
        "self_pay",
        "Self-pay, no insurance",
        "No coverage checks: a person confirms the price with the patient before the "
        "registration link goes.",
        {
            "steps": _steps_json(("eligibility", "same_similar", "authorization")),
            "custom_steps": [
                {
                    "key": "confirm_price",
                    "label": "Confirm the price with the patient",
                    "kind": "person_task",
                    "attach": "before",
                    "stage": "registration",
                    "instructions": "Call the patient, tell them the price and that insurance "
                    "is not billed, and note what they said.",
                    "role": "",
                    "template": "",
                    "to": "patient",
                    "when": {"all": [], "any": []},
                    "time_limit_hours": 24,
                }
            ],
            "rules": [],
            "timings": {},
        },
    ),
)
TEMPLATE_BY_KEY: dict[str, ProcessTemplate] = {t.key: t for t in TEMPLATES}


PROCESS_RULE_KIND = RuleKind(
    owner=PROCESS_OWNER,
    key=PROCESS_KIND,
    label="Intake process",
    scope_keys=PROCESS_SCOPE,
    validate=clean_process,
    schema=PROCESS_SCHEMA,
    description="The client's own intake process: the order of the steps, which are on, "
    "their autonomy and time limits, the client's own steps, when/then rules and timings, "
    "for every order, a payer or an order type. A person approves it; Intake applies it.",
)
"""Registered with the `rules` module by the host (`composition/rules/wiring.py`)."""
