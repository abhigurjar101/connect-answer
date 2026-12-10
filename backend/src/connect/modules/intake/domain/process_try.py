"""Trying a draft process on past orders, with what is already kept, changing nothing.

For each past order the draft is evaluated with the facts stored for it now: which steps it
would skip that ran, which it would run that a rule skipped, the stops for a person it
would add or no longer make, the messages it would send and the custom steps it would
open. A fact not stored for an old order is reported as not known, never guessed, and a
condition on it is false (as when the process runs). Rules that fire after waiting in a
step depend on time and are not tried.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import cast
from uuid import UUID

from connect.modules.intake.domain.process import (
    BLOCK_KINDS,
    CUSTOM_DONE,
    SKIP,
    STEP_STAGES,
    FactValue,
    Process,
    action_words,
    when_holds,
    would_words,
)
from connect.modules.intake.domain.templates import KIND_LABEL as MESSAGE_LABEL
from connect.modules.intake.domain.templates import PatientKind
from connect.modules.intake.domain.workflow import STAGE_LABEL, STAGES, Stage

DEFAULT_TRIES = 50
MAX_TRIES = 200


@dataclass(frozen=True, slots=True)
class PastOrder:
    """What is kept of one past order, as the try reads it."""

    case_id: UUID
    number: str
    stage: Stage
    state: str
    ran: frozenset[Stage]
    """The steps it has a result for."""
    marks: frozenset[str]
    facts: Mapping[str, FactValue]
    stops: tuple[str, ...] = ()
    """The reasons of the stops a process made on it ("Needs you" items it raised)."""


@dataclass(frozen=True, slots=True)
class Difference:
    case_id: UUID
    number: str
    stage: Stage
    state: str
    steps_skipped: tuple[str, ...] = ()
    steps_added: tuple[str, ...] = ()
    stops_added: tuple[str, ...] = ()
    stops_removed: tuple[str, ...] = ()
    messages: tuple[str, ...] = ()
    custom_steps: tuple[str, ...] = ()
    unknown_facts: tuple[str, ...] = ()

    @property
    def differs(self) -> bool:
        return bool(
            self.steps_skipped
            or self.steps_added
            or self.stops_added
            or self.stops_removed
            or self.messages
            or self.custom_steps
        )


@dataclass(frozen=True, slots=True)
class TryTotals:
    tried: int = 0
    differ: int = 0
    steps_skipped: int = 0
    steps_added: int = 0
    stops_added: int = 0
    stops_removed: int = 0
    messages: int = 0
    custom_steps: int = 0


@dataclass(frozen=True, slots=True)
class TryResult:
    differences: tuple[Difference, ...]
    totals: TryTotals
    notes: tuple[str, ...] = field(default_factory=tuple[str, ...])


def _reached(order: PastOrder) -> list[Stage]:
    """The steps the order got to: those it has a result for, and the one it is at."""
    found = set(order.ran)
    if order.stage in STEP_STAGES:
        found.add(order.stage)
    if order.state == "done" and not order.ran:
        found |= set(STEP_STAGES)
    return [stage for stage in STAGES if stage in found and stage in STEP_STAGES]


def try_one(process: Process, order: PastOrder) -> Difference:
    """What the draft would do differently on one past order."""
    reached = _reached(order)
    facts = order.facts
    off = {step.stage for step in process.steps if not step.on}
    if "qualify" in off:
        off.add("documents")
    would_skip: set[Stage] = set()
    stops: list[str] = []
    messages: list[str] = []
    for stage in reached:
        for rule in process.rules:
            if rule.step != stage or rule.at == "waiting_hours":
                continue
            if not when_holds(rule.when, facts):
                continue
            for action in rule.then:
                if action.kind == "skip_step":
                    target = action.step or rule.step
                    would_skip.add(target)
                    if target == "qualify":
                        would_skip.add("documents")
                elif action.kind in ("stop_for_person", "hold_order"):
                    stops.append(action.reason)
                elif action.kind == "send_message":
                    messages.append(f"{action_words(action, rule.step)} (rule '{rule.name}')")
    skipped_now = off | would_skip
    ran_then = {stage for stage in reached if stage in order.ran}
    skipped_then = {
        cast(Stage, mark.removeprefix(SKIP)) for mark in order.marks if mark.startswith(SKIP)
    }
    customs: list[str] = []
    for custom in process.custom_steps:
        if custom.stage not in reached or custom.stage in skipped_now:
            continue
        if not custom.when.empty and not when_holds(custom.when, facts):
            continue
        if f"{CUSTOM_DONE}{custom.key}" in order.marks:
            continue
        if custom.kind == "message":
            label = MESSAGE_LABEL.get(cast(PatientKind, custom.template), custom.template)
            messages.append(f"send the patient \"{label}\" (custom step '{custom.label}')")
        elif custom.kind in BLOCK_KINDS:
            customs.append(would_words(custom))
        else:
            customs.append(custom.label)
    named = {c.fact for rule in process.rules for c in (*rule.when.all, *rule.when.any)}
    named |= {c.fact for s in process.custom_steps for c in (*s.when.all, *s.when.any)}
    then = set(order.stops)
    return Difference(
        case_id=order.case_id,
        number=order.number,
        stage=order.stage,
        state=order.state,
        steps_skipped=tuple(
            STAGE_LABEL[s] for s in STAGES if s in ran_then and s in skipped_now and s != "review"
        ),
        steps_added=tuple(
            STAGE_LABEL[s] for s in STAGES if s in skipped_then and s not in skipped_now
        ),
        stops_added=tuple(dict.fromkeys(s for s in stops if s not in then)),
        stops_removed=tuple(s for s in order.stops if s not in stops),
        messages=tuple(dict.fromkeys(messages)),
        custom_steps=tuple(customs),
        unknown_facts=tuple(sorted(fact for fact in named if facts.get(fact) is None)),
    )


def try_process(process: Process, orders: Sequence[PastOrder]) -> TryResult:
    found = tuple(try_one(process, order) for order in orders)
    totals = TryTotals(
        tried=len(found),
        differ=sum(1 for d in found if d.differs),
        steps_skipped=sum(len(d.steps_skipped) for d in found),
        steps_added=sum(len(d.steps_added) for d in found),
        stops_added=sum(len(d.stops_added) for d in found),
        stops_removed=sum(len(d.stops_removed) for d in found),
        messages=sum(len(d.messages) for d in found),
        custom_steps=sum(len(d.custom_steps) for d in found),
    )
    notes: list[str] = [
        "Each order is tried with the facts kept for it now; nothing was sent or changed.",
    ]
    if any(rule.at == "waiting_hours" for rule in process.rules):
        notes.append("Rules that fire after waiting in a step depend on time and were not tried.")
    if any(d.unknown_facts for d in found):
        notes.append(
            "Some facts are not kept for older orders: a condition on a fact not known is "
            "false, as it is when the process runs."
        )
    return TryResult(found, totals, tuple(notes))


def stop_reason(detail: str) -> str:
    """The client's reason of a stop item, without the words naming the rule."""
    return detail.split(". From ", 1)[0].strip()
