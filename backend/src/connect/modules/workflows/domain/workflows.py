"""A workflow definition, its stages and allowed moves, a record's running instance, and
the rules of a move.

The generic part knows nothing of any owner's records. A module registers a record kind
(its owner, the record type, the word for one record, the named checks its code runs and
its default definition). A definition is one version of the workflow of one record type:
a draft, then approved by a person, then retired. An instance is one record's place in
the workflow: its stage, since when, and whether it is frozen.

The rules of a move:

- The move must be in the definition, from the instance's stage to an active stage.
- The definition says who may make it: a person, an AI employee, or a timer.
- A frozen instance does not move until a person unfreezes it.
- A move may need a reason, of at most `MAX_REASON` characters.
- The named checks of the move run in the owner's code, through the check port the owner
  registers. A refusal blocks the move. The model proposes, code decides.
- A move may carry a timer: after a number of hours or days in its stage, a timer makes
  it. At most one timed move leaves a stage, never from a done or cancelled stage.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ConflictError, PermissionDeniedError, ValidationError

StageKind = Literal["start", "working", "waiting", "done", "cancelled"]
STAGE_KINDS: tuple[StageKind, ...] = get_args(StageKind)

Origin = Literal["person", "employee", "timer"]
"""Who makes a move: a person, an AI employee (or the module that runs it), or a timer."""
ORIGINS: tuple[Origin, ...] = get_args(Origin)

LineOrigin = Literal["person", "employee", "timer", "system"]
"""Who wrote a history line. `system` is the runtime itself: an instance started for a
record older than the runtime, or put back in step with its owner's record."""
LINE_ORIGINS: tuple[LineOrigin, ...] = get_args(LineOrigin)

State = Literal["draft", "approved", "retired"]
STATES: tuple[State, ...] = get_args(State)

DefinitionOrigin = Literal["person", "employee", "system"]
"""Who made a version: a person, an AI employee that proposed it, or the runtime that
installed the owner's default."""
DEFINITION_ORIGINS: tuple[DefinitionOrigin, ...] = get_args(DefinitionOrigin)

DefinitionSource = Literal["person", "default", "legacy"]
InstanceSource = Literal["owner", "backfill", "legacy"]
"""Where an instance came from: its owner started it with the record, the runtime started
it on the first move of a record older than the runtime, or a loader of the existing
product's records."""

TimeUnit = Literal["hours", "days"]
TIME_UNITS: tuple[TimeUnit, ...] = get_args(TimeUnit)

DefinitionAction = Literal[
    "installed", "created", "proposed", "changed", "approved", "superseded", "retired"
]
DEFINITION_ACTIONS: tuple[DefinitionAction, ...] = get_args(DefinitionAction)

InstanceAction = Literal["started", "moved", "synced", "frozen", "unfrozen"]
INSTANCE_ACTIONS: tuple[InstanceAction, ...] = get_args(InstanceAction)

MAX_STAGES = 60
MAX_MOVES = 500
MAX_CHECKS = 80
"""Per move. The built-in order workflow names every order check on each move: 21 before
wave 3, about 56 after it (H1 adds 20, H2 about 15)."""
MAX_NAME = 120
MAX_LABEL = 80
MAX_NOTE = 1000
MAX_REASON = 500
MAX_HOURS = 24 * 365
"""The longest timer: a year."""

_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


@dataclass(frozen=True, slots=True)
class Stage:
    key: str
    label: str
    order: int
    kind: StageKind
    active: bool = True


@dataclass(frozen=True, slots=True)
class Timer:
    """After this long in the stage, a timer makes the move."""

    amount: int
    unit: TimeUnit

    @property
    def delta(self) -> timedelta:
        return timedelta(hours=self.amount * (24 if self.unit == "days" else 1))

    @property
    def words(self) -> str:
        single = self.unit[:-1]
        return f"{self.amount} {single if self.amount == 1 else self.unit}"


@dataclass(frozen=True, slots=True)
class Move:
    from_stage: str
    to_stage: str
    by: frozenset[Origin] = frozenset({"person"})
    reason_required: bool = False
    checks: tuple[str, ...] = ()
    """The owner's named checks that must pass before the move."""
    after: Timer | None = None


@dataclass(frozen=True, slots=True)
class DefinitionSpec:
    """What a definition holds, as a person writes it or an owner gives its default."""

    name: str
    stages: tuple[Stage, ...]
    moves: tuple[Move, ...]


@dataclass(frozen=True, slots=True)
class RecordKind:
    """A kind of record that has a workflow, registered by the module that owns it."""

    owner: str
    record_type: str
    noun: str
    """The word for one record, such as "order"."""
    default: DefinitionSpec
    """Installed as version 1 the first time a tenant's workflow of this kind is used."""
    checks: frozenset[str] = frozenset()
    """The named checks the owner's code runs. A move may name only these."""
    fixed_stages: bool = False
    """The owner's code knows each stage by its key: a version keeps the default's keys,
    and only their labels, order, moves, checks and timers change."""
    owner_moves: bool = False
    """The owner keeps the stage on its own record and moves it itself, so a move is asked
    of the owner (a timer's through its mover), never made from the workflow routes."""


@dataclass(frozen=True, slots=True)
class Actor:
    """Who does something: a person (a user id), an AI employee (its key), or a timer."""

    origin: Origin
    user_id: UUID | None = None
    employee: str = ""

    @classmethod
    def person(cls, user_id: UUID) -> Actor:
        return cls("person", user_id=user_id)

    @classmethod
    def ai_employee(cls, key: str, user_id: UUID | None = None) -> Actor:
        return cls("employee", user_id=user_id, employee=key.strip())

    @classmethod
    def timer(cls) -> Actor:
        return cls("timer")


@dataclass(frozen=True, slots=True)
class Definition:
    id: UUID
    tenant_id: UUID
    owner: str
    record_type: str
    name: str
    version: int
    state: State
    stages: tuple[Stage, ...]
    moves: tuple[Move, ...]
    created_at: datetime
    updated_at: datetime
    origin: DefinitionOrigin = "person"
    proposed_by: str = ""
    """The AI employee that proposed the draft. Empty otherwise."""
    created_by: UUID | None = None
    updated_by: UUID | None = None
    approved_at: datetime | None = None
    approved_by: UUID | None = None
    """None only for an owner's default, which the runtime installed."""
    retired_at: datetime | None = None
    retired_by: UUID | None = None
    retire_reason: str = ""
    note: str = ""
    source: DefinitionSource = "person"
    legacy_id: str | None = None
    """The workflow's id in the existing product, for loading it later. Never shown in a
    browser."""

    def stage(self, key: str) -> Stage | None:
        return next((stage for stage in self.stages if stage.key == key), None)

    def move(self, from_stage: str, to_stage: str) -> Move | None:
        return next(
            (m for m in self.moves if m.from_stage == from_stage and m.to_stage == to_stage),
            None,
        )

    @property
    def timed(self) -> tuple[Move, ...]:
        return tuple(move for move in self.moves if move.after is not None)

    def label(self, key: str) -> str:
        found = self.stage(key)
        return found.label if found is not None else key


@dataclass(frozen=True, slots=True)
class DefinitionLine:
    """One change to a definition. Only ever added."""

    id: UUID
    tenant_id: UUID
    definition_id: UUID
    at: datetime
    action: DefinitionAction
    state: State
    """The state after the change."""
    by_user: UUID | None = None
    by_employee: str = ""
    note: str = ""


@dataclass(frozen=True, slots=True)
class Instance:
    """One record's place in its workflow. The record belongs to its owner; no database key
    points at it."""

    id: UUID
    tenant_id: UUID
    definition_id: UUID
    definition_version: int
    owner: str
    record_type: str
    record_id: UUID
    stage: str
    entered_at: datetime
    created_at: datetime
    updated_at: datetime
    frozen: bool = False
    frozen_reason: str = ""
    frozen_by: UUID | None = None
    frozen_at: datetime | None = None
    source: InstanceSource = "owner"
    legacy_id: str | None = None
    """The record's place in the existing product, for loading it later. Never shown in a
    browser."""


@dataclass(frozen=True, slots=True)
class InstanceLine:
    """One line of an instance's history: a start, a move, a freeze. Only ever added."""

    id: UUID
    tenant_id: UUID
    instance_id: UUID
    action: InstanceAction
    to_stage: str
    at: datetime
    origin: LineOrigin
    from_stage: str | None = None
    by_user: UUID | None = None
    by_employee: str = ""
    reason: str = ""


@dataclass(frozen=True, slots=True)
class Due:
    """A timed move that is due for one instance."""

    instance_id: UUID
    record_type: str
    record_id: UUID
    from_stage: str
    to_stage: str
    reason: str


def _literal[T: str](value: object, options: tuple[T, ...], what: str) -> T:
    for option in options:
        if option == value:
            return option
    raise ValidationError(f"{value} is not {what}")


def state_of(value: object) -> State:
    return _literal(value, STATES, "a workflow state")


def stage_kind_of(value: object) -> StageKind:
    return _literal(value, STAGE_KINDS, "a kind of stage")


def origin_of(value: object) -> Origin:
    return _literal(value, ORIGINS, "who can make a move")


def line_origin_of(value: object) -> LineOrigin:
    return _literal(value, LINE_ORIGINS, "who made a move")


def unit_of(value: object) -> TimeUnit:
    return _literal(value, TIME_UNITS, "hours or days")


def definition_origin_of(value: object) -> DefinitionOrigin:
    return _literal(value, DEFINITION_ORIGINS, "who made a workflow")


def definition_action_of(value: object) -> DefinitionAction:
    return _literal(value, DEFINITION_ACTIONS, "a workflow change")


def instance_action_of(value: object) -> InstanceAction:
    return _literal(value, INSTANCE_ACTIONS, "a workflow step")


def a_or_an(noun: str) -> str:
    return f"an {noun}" if noun[:1].lower() in "aeiou" else f"a {noun}"


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def clean_text(value: object, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def clean_reason(value: object) -> str:
    cleaned = " ".join(str(value or "").split())
    if len(cleaned) > MAX_REASON:
        raise ValidationError(f"the reason can be at most {MAX_REASON} characters")
    return cleaned


def clean_note(value: object) -> str:
    cleaned = " ".join(str(value or "").split())
    if len(cleaned) > MAX_NOTE:
        raise ValidationError(f"a note can be at most {MAX_NOTE} characters")
    return cleaned


def must_be_person(actor: Actor, what: str) -> UUID:
    """Only a person may do this. An AI employee proposes; it never decides."""
    if actor.origin != "person" or actor.user_id is None:
        raise PermissionDeniedError(f"only a person can {what} a workflow")
    return actor.user_id


def _clean_stages(kind: RecordKind, stages: Sequence[Stage]) -> tuple[Stage, ...]:
    if not stages:
        raise ValidationError("a workflow needs at least one stage")
    if len(stages) > MAX_STAGES:
        raise ValidationError(f"a workflow can have at most {MAX_STAGES} stages")
    cleaned: list[Stage] = []
    seen: set[str] = set()
    for stage in stages:
        key = stage.key.strip()
        if not _KEY.match(key):
            raise ValidationError(f"{key[:40]} is not a stage key (small letters, digits, _)")
        if key in seen:
            raise ValidationError(f"the stage {key} is given twice")
        seen.add(key)
        label = clean_text(stage.label, MAX_LABEL + 1)
        if not label:
            raise ValidationError(f"the stage {key} needs a label")
        if len(label) > MAX_LABEL:
            raise ValidationError(f"a stage label can be at most {MAX_LABEL} characters")
        if not 0 <= stage.order <= 9999:
            raise ValidationError("a stage's order is from 0 to 9999")
        cleaned.append(
            Stage(
                key=key,
                label=label,
                order=stage.order,
                kind=stage_kind_of(stage.kind),
                active=stage.active,
            )
        )
    starts = [stage for stage in cleaned if stage.kind == "start" and stage.active]
    if len(starts) != 1:
        raise ValidationError("a workflow has exactly one active start stage")
    if kind.fixed_stages:
        wanted = {stage.key for stage in kind.default.stages}
        if seen != wanted:
            names = ", ".join(stage.key for stage in kind.default.stages)
            raise ValidationError(
                f"the stages of {a_or_an(kind.noun)} are fixed by {kind.owner}: {names}"
            )
    return tuple(sorted(cleaned, key=lambda stage: (stage.order, stage.key)))


def _clean_moves(
    kind: RecordKind, stages: Sequence[Stage], moves: Sequence[Move]
) -> tuple[Move, ...]:
    if len(moves) > MAX_MOVES:
        raise ValidationError(f"a workflow can have at most {MAX_MOVES} moves")
    by_key = {stage.key: stage for stage in stages}
    timed_to: dict[str, int] = {}
    for move in moves:
        if move.after is not None:
            timed_to[move.to_stage.strip()] = timed_to.get(move.to_stage.strip(), 0) + 1
    for key, count in timed_to.items():
        target = by_key.get(key)
        if target is None or not target.active:
            verb, them = ("goes", "it") if count == 1 else ("go", "them")
            raise ConflictError(
                f"{plural(count, 'timed move')} {verb} to the stage {key}: change {them} "
                "before removing or switching off the stage"
            )
    cleaned: list[Move] = []
    pairs: set[tuple[str, str]] = set()
    timed_from: set[str] = set()
    for move in moves:
        start, end = move.from_stage.strip(), move.to_stage.strip()
        if start not in by_key or end not in by_key:
            raise ValidationError(f"the move from {start} to {end} names a stage not there")
        if start == end:
            raise ValidationError(f"a move from {start} must go to another stage")
        if (start, end) in pairs:
            raise ValidationError(f"the move from {start} to {end} is given twice")
        pairs.add((start, end))
        checks = tuple(dict.fromkeys(name.strip() for name in move.checks if name.strip()))
        if len(checks) > MAX_CHECKS:
            raise ValidationError(f"a move can name at most {MAX_CHECKS} checks")
        unknown = [name for name in checks if name not in kind.checks]
        if unknown:
            raise ValidationError(f"{unknown[0][:40]} is not a check of {kind.owner}")
        after = move.after
        people: tuple[Origin, ...] = tuple(origin_of(o) for o in move.by if o != "timer")
        by: frozenset[Origin] = frozenset(people)
        if after is not None:
            unit = unit_of(after.unit)
            hours = after.amount * (24 if unit == "days" else 1)
            if after.amount < 1 or hours > MAX_HOURS:
                raise ValidationError("a timer runs from 1 hour to 365 days")
            if by_key[start].kind in ("done", "cancelled"):
                raise ValidationError(f"no timed move leaves the stage {start}")
            if start in timed_from:
                raise ValidationError(f"only one timed move can leave the stage {start}")
            timed_from.add(start)
            after = Timer(after.amount, unit)
            by = frozenset((*people, "timer"))
        if not by:
            raise ValidationError(f"say who can make the move from {start} to {end}")
        cleaned.append(
            Move(
                from_stage=start,
                to_stage=end,
                by=by,
                reason_required=move.reason_required,
                checks=checks,
                after=after,
            )
        )
    return tuple(cleaned)


def clean_definition(
    kind: RecordKind, name: str, stages: Sequence[Stage], moves: Sequence[Move]
) -> DefinitionSpec:
    """The definition cleaned, or a `ValidationError` (a `ConflictError` with the count when
    a timed move goes to a stage that is removed or switched off)."""
    cleaned_name = clean_text(name, MAX_NAME + 1) or kind.default.name
    if len(cleaned_name) > MAX_NAME:
        raise ValidationError(f"a workflow's name can be at most {MAX_NAME} characters")
    cleaned_stages = _clean_stages(kind, stages)
    return DefinitionSpec(
        name=cleaned_name,
        stages=cleaned_stages,
        moves=_clean_moves(kind, cleaned_stages, moves),
    )


def stage_blockers(spec: DefinitionSpec, counts: Mapping[str, int]) -> dict[str, int]:
    """The stages that hold instances and are removed or switched off in `spec`."""
    kept = {stage.key for stage in spec.stages if stage.active}
    return {key: count for key, count in counts.items() if count > 0 and key not in kept}


def blockers_message(
    kind: RecordKind, blockers: Mapping[str, int], labels: Mapping[str, str]
) -> str:
    total = sum(blockers.values())
    where = ", ".join(labels.get(key, key) for key in blockers)
    verb = "is" if total == 1 else "are"
    return (
        f"{plural(total, kind.noun)} {verb} still in {where}: move them before removing or "
        "switching off the stage"
    )


def check_move(
    kind: RecordKind,
    definition: Definition,
    instance: Instance,
    to: str,
    origin: Origin,
    reason: str,
) -> tuple[Move, str]:
    """The move and its reason, cleaned, when the definition allows it. Otherwise a
    `ConflictError` or `ValidationError` that says why."""
    noun = kind.noun
    target = definition.stage(to)
    if target is None:
        raise ValidationError(f"{to[:40]} is not a stage of the {noun} workflow")
    if to == instance.stage:
        raise ConflictError(f"the {noun} is already {target.label.lower()}")
    move = definition.move(instance.stage, to)
    if move is None:
        raise ConflictError(
            f"{a_or_an(noun)} that is {definition.label(instance.stage).lower()} cannot be "
            f"made {target.label.lower()}"
        )
    if not target.active:
        raise ConflictError(f"the stage {target.label} is switched off")
    if origin not in move.by:
        who = {"person": "a person", "employee": "an AI employee", "timer": "a timer"}[origin]
        raise ConflictError(
            f"{who} cannot move {a_or_an(noun)} from {definition.label(instance.stage)} to "
            f"{target.label}"
        )
    if instance.frozen:
        detail = f": {instance.frozen_reason}" if instance.frozen_reason else ""
        raise ConflictError(f"the {noun} is frozen{detail}")
    cleaned = clean_reason(reason)
    if not cleaned and move.reason_required:
        raise ValidationError("say why the status changes")
    return move, cleaned


def is_due(instance: Instance, move: Move, now: datetime) -> bool:
    return (
        move.after is not None
        and not instance.frozen
        and instance.stage == move.from_stage
        and instance.entered_at + move.after.delta <= now
    )


def timer_reason(definition: Definition, move: Move) -> str:
    if move.after is None:
        return ""
    return f"after {move.after.words} in {definition.label(move.from_stage)}"


def check_names(moves: Iterable[Move]) -> frozenset[str]:
    return frozenset(name for move in moves for name in move.checks)


@dataclass(frozen=True, slots=True)
class Applied:
    """A move made: the instance after it and its history line."""

    instance: Instance
    line: InstanceLine
    reason: str = ""
    synced: bool = False
    """The instance was put back in step with its owner's record before the move."""


# ---- the running-workflow viewer ----------------------------------------------------------

RunStatus = Literal["running", "paused", "finished"]
"""Running: not frozen and not in a done or cancelled stage. Paused: frozen. Finished: in a
done or cancelled stage."""
RUN_STATUSES: tuple[RunStatus, ...] = get_args(RunStatus)

StepState = Literal["passed", "current", "ahead", "off"]


def run_status_of(value: object) -> RunStatus:
    return _literal(value, RUN_STATUSES, "running, paused or finished")


def finished_stages(stages: Iterable[Stage]) -> frozenset[str]:
    """The stages where a workflow is over."""
    return frozenset(stage.key for stage in stages if stage.kind in ("done", "cancelled"))


def run_status(instance: Instance, finished: frozenset[str]) -> RunStatus:
    if instance.stage in finished:
        return "finished"
    return "paused" if instance.frozen else "running"


@dataclass(frozen=True, slots=True)
class Step:
    """One stage of a run, as the viewer shows it."""

    key: str
    label: str
    kind: StageKind
    state: StepState
    entered_at: datetime | None = None
    """When the record last entered it, for a stage it passed through or is in."""


def steps_of(
    definition: Definition, instance: Instance, lines: Sequence[InstanceLine]
) -> tuple[Step, ...]:
    """Every stage in order: the one the record is in, those it passed through (by its
    history), those ahead, and those switched off."""
    entered: dict[str, datetime] = {}
    for line in lines:
        if line.action in ("started", "moved", "synced"):
            entered[line.to_stage] = line.at
    steps: list[Step] = []
    for stage in definition.stages:
        if stage.key == instance.stage:
            state: StepState = "current"
        elif stage.key in entered:
            state = "passed"
        elif not stage.active:
            state = "off"
        else:
            state = "ahead"
        at = instance.entered_at if state == "current" else entered.get(stage.key)
        steps.append(Step(stage.key, stage.label, stage.kind, state, at))
    return tuple(steps)


@dataclass(frozen=True, slots=True)
class Wait:
    """A timed move waiting on the record: when it falls due, and whether a freeze holds
    it."""

    to_stage: str
    label: str
    due_at: datetime
    paused: bool


def waits_of(definition: Definition, instance: Instance) -> tuple[Wait, ...]:
    return tuple(
        Wait(
            to_stage=move.to_stage,
            label=definition.label(move.to_stage),
            due_at=instance.entered_at + move.after.delta,
            paused=instance.frozen,
        )
        for move in definition.timed
        if move.from_stage == instance.stage and move.after is not None
    )


def cancel_move(definition: Definition, stage: str) -> Move | None:
    """The move a person may make from `stage` to an active cancelled stage, if any."""
    for move in definition.moves:
        target = definition.stage(move.to_stage)
        if (
            move.from_stage == stage
            and target is not None
            and target.active
            and target.kind == "cancelled"
            and "person" in move.by
        ):
            return move
    return None
