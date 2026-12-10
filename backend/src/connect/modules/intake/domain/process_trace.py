"""A test run of a process on one fax: what each card of the flow would do, sending and
saving nothing.

The flow is the one the editor shows: the fixed first steps, then each step of the
process with the custom steps attached before and after it. For each card the trace says
what was read, which rules hold and what they would do, and what a block would do at the
level it would run at: "would send this message", "would run agent X with these inputs",
"would open a task for a person". Nothing here sends, saves or asks an outside system;
the steps' own outside checks (eligibility, Same or Similar, the payer) are not run. A
fact not known makes its condition false, as when the process runs.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal, cast

from connect.modules.intake.domain.fields import CATALOG as FIELD_CATALOG
from connect.modules.intake.domain.process import (
    AGENT_NOTE,
    FIXED_START,
    LEVEL,
    RANK,
    SKIP,
    VOICE_PURPOSE_LABEL,
    AgentStanding,
    Applied,
    CustomStep,
    FactValue,
    Process,
    ProcessRule,
    action_words,
    agent_gate,
    effective_settings,
    fire,
    when_holds,
    when_words,
)
from connect.modules.intake.domain.templates import KIND_LABEL as MESSAGE_LABEL
from connect.modules.intake.domain.templates import PatientKind
from connect.modules.intake.domain.workflow import (
    AUTONOMY_LEVELS,
    OWNER,
    STAGE_LABEL,
    Autonomy,
    Settings,
    Stage,
    SubEmployee,
    may,
)

Outcome = Literal["fixed", "runs", "off", "skipped", "not_met", "waits", "stops", "noted"]
"""What a card would do: `runs` goes on by itself, `waits` waits for a person, `stops` a
rule stops the order for a person, `noted` Shadow only notes it, `not_met` its "only when"
is not true, `off` its step is off, `skipped` a rule skips it."""

_FIELD_LABEL = {spec.name: spec.label for spec in FIELD_CATALOG}
TEST_RUN_NOTE = "A test run sends nothing and saves nothing. No order, message or task is made."


@dataclass(frozen=True, slots=True)
class TraceCard:
    key: str
    """`fixed:<stage>`, `step:<stage>` or `custom:<key>`, as the editor's flow names it."""
    kind: Literal["fixed", "step", "block"]
    label: str
    outcome: Outcome
    level: Autonomy | None = None
    lines: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TraceInput:
    """What is known of the one fax the process is tried on."""

    facts: Mapping[str, FactValue]
    values: Sequence[tuple[str, str]] = ()
    """Field name and value, as read from the fax."""
    pages: Sequence[tuple[str, tuple[int, ...]]] = ()
    """What each document of the fax is, with its pages."""
    agents: Mapping[str, AgentStanding | None] = field(
        default_factory=dict[str, AgentStanding | None]
    )
    """Each browser agent block's agent standing, by agent id. None: agents not set up."""
    senders: Mapping[str, SubEmployee] = field(default_factory=dict[str, SubEmployee])
    """The team member who sends each patient message."""


@dataclass(frozen=True, slots=True)
class Trace:
    cards: tuple[TraceCard, ...]
    notes: tuple[str, ...]
    unknown_facts: tuple[str, ...] = ()


def _value(values: Sequence[tuple[str, str]], name: str) -> str:
    return next((value for found, value in values if found == name and value.strip()), "")


def _fixed(stage: Stage, given: TraceInput) -> TraceCard:
    lines: list[str] = []
    if stage == "sort":
        lines = [
            f"{label}: page{'s' if len(p) != 1 else ''} {_pages(p)}" for label, p in given.pages
        ]
        if not lines:
            lines = ["No pages sorted for this fax."]
    elif stage == "read":
        lines = [f"{_FIELD_LABEL.get(n, n)}: {v}" for n, v in given.values if v.strip()]
        if not lines:
            lines = ["No values read from this fax."]
    elif stage == "patient":
        new = given.facts.get("patient.is_new")
        lines = [
            "A new patient would be added."
            if new is True
            else "The patient is on file."
            if new is False
            else "No patient matched yet."
        ]
    else:
        kind = given.facts.get("order.type")
        payer = given.facts.get("payer.id")
        codes = given.facts.get("order.item_codes")
        lines = [
            f"Order type: {kind or 'not known'}",
            f"Payer: {payer or 'not known'}",
            f"Items: {', '.join(codes) if isinstance(codes, tuple) and codes else 'not known'}",
        ]
    return TraceCard(f"fixed:{stage}", "fixed", STAGE_LABEL[stage], "fixed", None, tuple(lines))


def _pages(pages: tuple[int, ...]) -> str:
    return ", ".join(str(p) for p in pages)


def _rule_lines(
    process: Process, moment: str, stage: Stage, given: TraceInput, *, prefix: str
) -> list[str]:
    lines: list[str] = []
    for rule in process.rules:
        if rule.step != stage or rule.at != moment:
            continue
        if when_holds(rule.when, given.facts):
            done = "; ".join(action_words(a, rule.step) for a in rule.then)
            lines.append(f"{prefix}rule '{rule.name}' holds: would {done}.")
        else:
            lines.append(
                f"{prefix}rule '{rule.name}' does not hold ({when_words(rule.when) or 'always'})."
            )
    return lines


def _waiting_lines(process: Process, stage: Stage) -> list[str]:
    return [
        f"Rule '{rule.name}' fires after {rule.hours} hours in this step: not tried here."
        for rule in process.rules
        if rule.step == stage and rule.at == "waiting_hours"
    ]


def _block(custom: CustomStep, level: Autonomy, given: TraceInput) -> tuple[Outcome, list[str]]:
    if custom.kind == "wait":
        hours = custom.wait_hours or 1
        return "runs", [f"Would wait {hours} hour{'s' if hours != 1 else ''}, then go on."]
    if custom.kind == "voice_call":
        purpose = VOICE_PURPOSE_LABEL.get(custom.voice_purpose, custom.voice_purpose)
        if level == "shadow":
            return "noted", [f'Shadow: would only note the call "{purpose}".']
        return "waits", [
            f'Opens a task for a person to make the call "{purpose}": calls from a process '
            "step are not switched on yet."
        ]
    standing = given.agents.get(custom.agent_id)
    decision = agent_gate(level, standing)
    inputs = [(name, source, _value(given.values, source)) for name, source in custom.agent_inputs]
    given_words = ", ".join(
        f"{name} = {value or '(empty)'} (from {_FIELD_LABEL.get(source, source)})"
        for name, source, value in inputs
    )
    outputs = ", ".join(
        f"{name} into {'a note' if to == AGENT_NOTE else _FIELD_LABEL.get(to, to)}"
        for name, to in custom.agent_outputs
    )
    lines: list[str] = []
    if decision.gate == "record":
        lines.append(f'Shadow: would only note that agent "{custom.agent_name}" would run.')
        outcome: Outcome = "noted"
    elif decision.gate == "ask":
        why = f" ({decision.reason})" if decision.reason else ""
        lines.append(f'Would wait for a person to press Run on agent "{custom.agent_name}"{why}.')
        outcome = "waits"
    else:
        missing = [source for _, source, value in inputs if not value]
        if missing:
            names = ", ".join(_FIELD_LABEL.get(m, m) for m in missing)
            lines.append(f"Would wait for a person: the order has no {names} to give the agent.")
            outcome = "waits"
        else:
            lines.append(f'Would run agent "{custom.agent_name}" by itself.')
            outcome = "runs"
    if given_words:
        lines.append(f"With these inputs: {given_words}.")
    if outputs:
        lines.append(f"Would put {outputs}.")
    lines.append("Not run: this is a test run.")
    return outcome, lines


def _message(
    custom: CustomStep, stage: Stage, settings: Settings, given: TraceInput
) -> tuple[Outcome, list[str]]:
    label = MESSAGE_LABEL.get(cast(PatientKind, custom.template), custom.template)
    sender = given.senders.get(custom.template, OWNER[stage])
    level = min(
        (settings.level(sender), settings.level(OWNER[stage])), key=lambda found: RANK[found]
    )
    facts = given.facts
    if "patient.is_new" not in facts:
        return "noted", [f'"{label}" would not be sent: there is no patient on the order yet.']
    if may(level, "patient_message") == "stop":
        return "noted", [f'Shadow: would only note "{label}"; nothing is sent at Shadow.']
    if not (facts.get("patient.consents_text") or facts.get("patient.has_email")):
        return "noted", [f'"{label}" would not be sent: no consent on file to message the patient.']
    return "runs", [
        f'Would send the patient "{label}", inside your contact hours. Not sent: this is a '
        "test run."
    ]


def _custom_card(
    custom: CustomStep,
    stage_runs: bool,
    level: Autonomy,
    settings: Settings,
    given: TraceInput,
) -> TraceCard:
    key = f"custom:{custom.key}"
    if not stage_runs:
        return TraceCard(
            key,
            "block",
            custom.label,
            "off",
            level,
            (f"Not done: {STAGE_LABEL[custom.stage]} is off or skipped.",),
        )
    if not custom.when.empty and not when_holds(custom.when, given.facts):
        return TraceCard(
            key,
            "block",
            custom.label,
            "not_met",
            level,
            (f"Not done: only when {when_words(custom.when)}, which is not true for this fax.",),
        )
    if custom.kind == "person_task":
        who = f"the {custom.role} role" if custom.role else "a person"
        return TraceCard(
            key,
            "block",
            custom.label,
            "waits",
            level,
            (
                f'Would open a task for {who}: "{custom.label}". The order would wait until '
                "it is done.",
            ),
        )
    if custom.kind == "message":
        outcome, lines = _message(custom, custom.stage, settings, given)
    else:
        outcome, lines = _block(custom, level, given)
    return TraceCard(key, "block", custom.label, outcome, level, tuple(lines))


def _level(settings: Settings, stage: Stage) -> Autonomy:
    found = settings.level(OWNER[stage])
    return found if found in AUTONOMY_LEVELS else "shadow"


def trace(process: Process, base: Settings, given: TraceInput) -> Trace:
    """What each card of the flow would do for this fax. Pure: it sends and saves nothing."""
    applied = Applied(process, rule_set_id="test", version=0, name="test")
    cards: list[TraceCard] = [_fixed(stage, given) for stage in FIXED_START]
    marks: set[str] = set()
    skipped_by: dict[Stage, str] = {}
    for step in process.steps:
        stage = step.stage
        settings = effective_settings(base, applied, stage, frozenset(marks))
        entered = stage == "review" or settings.runs(stage)
        lines: list[str] = []
        stopped = False
        if entered:
            # The rules on entering the step, with what earlier rules marked.
            lines.extend(_rule_lines(process, "entering", stage, given, prefix="On entering: "))
            for fired in fire(process, "entering", stage, given.facts, frozenset()):
                action = fired.action
                _mark(fired.rule, action.kind, action.step, action.level, marks)
                if action.kind == "skip_step":
                    target = action.step or fired.rule.step
                    skipped_by.setdefault(target, fired.rule.name)
                    if target == "qualify":
                        skipped_by.setdefault("documents", fired.rule.name)
                if action.kind in ("stop_for_person", "hold_order"):
                    stopped = True
            settings = effective_settings(base, applied, stage, frozenset(marks))
        runs = stage == "review" or settings.runs(stage)
        level = _level(settings, stage)
        before = [c for c in process.custom_steps if c.attach == "before" and c.stage == stage]
        cards.extend(_custom_card(c, runs, level, settings, given) for c in before)
        if not runs:
            why = skipped_by.get(stage)
            outcome: Outcome = "skipped" if why else "off"
            lines.append(f"Skipped by rule '{why}'." if why else "Off in this process.")
        else:
            outcome = "stops" if stopped else "runs"
            lines.append(
                f"Would run at {level.capitalize()}. Its outside checks are not run in a test run."
            )
            if stopped:
                lines.append("The order would stop here for a person, then go on when they say.")
            lines.extend(_rule_lines(process, "finished", stage, given, prefix="When finished: "))
            lines.extend(_waiting_lines(process, stage))
        cards.append(
            TraceCard(f"step:{stage}", "step", STAGE_LABEL[stage], outcome, level, tuple(lines))
        )
        after = [c for c in process.custom_steps if c.attach == "after" and c.stage == stage]
        cards.extend(_custom_card(c, runs, level, settings, given) for c in after)
    named = {c.fact for rule in process.rules for c in (*rule.when.all, *rule.when.any)}
    named |= {c.fact for s in process.custom_steps for c in (*s.when.all, *s.when.any)}
    unknown = tuple(sorted(fact for fact in named if given.facts.get(fact) is None))
    notes = [TEST_RUN_NOTE]
    if unknown:
        notes.append(
            "Some facts are not known for this fax: a condition on a fact not known is false, "
            "as it is when the process runs."
        )
    return Trace(tuple(cards), tuple(notes), unknown)


def _mark(
    rule: ProcessRule,
    kind: str,
    step: Stage | None,
    level: Autonomy | None,
    marks: set[str],
) -> None:
    target = step or rule.step
    if kind == "skip_step":
        marks.add(f"{SKIP}{target}")
        if target == "qualify":
            marks.add(f"{SKIP}documents")
    elif kind == "set_autonomy" and level is not None:
        prefix = f"{LEVEL}{target}:"
        for old in [m for m in marks if m.startswith(prefix)]:
            marks.discard(old)
        marks.add(f"{prefix}{level}")
