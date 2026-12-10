"""Workflows in memory, with an invented record kind ("ticket"): a definition is checked,
the owner's default is installed once, a draft is changed and approved and its records
follow it, a stage that holds records is not switched off and a timed move's target is not
removed (409 with the count), retiring, only a person approves; a move follows the
definition (allowed, by whom, frozen, reason, named checks) with its history; freezing and
unfreezing; an owner that moves its own records; and the timed moves, idempotent and never
for a frozen record. All names are invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.workflows.application.service import WorkflowService
from connect.modules.workflows.domain.workflows import (
    Actor,
    DefinitionSpec,
    Move,
    RecordKind,
    Stage,
    Timer,
    clean_definition,
)
from connect.modules.workflows.tests.fakes import (
    MemoryWorkflowStore,
    NamedChecks,
    RecordingMover,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
START = datetime(2026, 11, 26, 9, tzinfo=UTC)

STAGES = (
    Stage("new", "New", 0, "start"),
    Stage("working", "Working", 10, "working"),
    Stage("waiting", "Waiting", 20, "waiting"),
    Stage("closed", "Closed", 30, "done"),
    Stage("dropped", "Dropped", 40, "cancelled"),
)
MOVES = (
    Move("new", "working", frozenset({"person", "employee"}), checks=("has_owner",)),
    Move("working", "waiting", frozenset({"person"}), reason_required=True),
    Move("waiting", "working", frozenset({"person"})),
    Move("working", "closed", frozenset({"person"}), checks=("has_owner", "has_answer")),
    Move("new", "dropped", frozenset({"person"}), reason_required=True),
)
TICKET = RecordKind(
    owner="helpdesk",
    record_type="ticket",
    noun="ticket",
    default=DefinitionSpec("Tickets", STAGES, MOVES),
    checks=frozenset({"has_owner", "has_answer"}),
)


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


class Rig:
    def __init__(self, *kinds: RecordKind, checks: NamedChecks | None = None) -> None:
        self.store = MemoryWorkflowStore()
        self.clock = Clock()
        self.checks = checks or NamedChecks()
        self.mover = RecordingMover()
        self.service = WorkflowService(
            self.store,
            kinds or (TICKET,),
            checks={"ticket": self.checks},
            movers={"owned": self.mover},
            now=self.clock,
        )
        self.person = Actor.person(USER)

    async def ticket(self) -> UUID:
        record = uuid4()
        await self.service.start(TENANT, "ticket", record, "new", self.person)
        return record


def test_a_definition_is_checked() -> None:
    def clean(stages: tuple[Stage, ...], moves: tuple[Move, ...] = ()) -> DefinitionSpec:
        return clean_definition(TICKET, "", stages, moves)

    assert clean(STAGES, MOVES).name == "Tickets"
    with pytest.raises(ValidationError, match="exactly one active start stage"):
        clean((Stage("a", "A", 0, "working"),))
    with pytest.raises(ValidationError, match="given twice"):
        clean((Stage("a", "A", 0, "start"), Stage("a", "B", 1, "done")))
    with pytest.raises(ValidationError, match="not a stage key"):
        clean((Stage("Bad Key", "A", 0, "start"),))
    with pytest.raises(ValidationError, match="not a check of helpdesk"):
        clean(STAGES, (Move("new", "working", checks=("made_up",)),))
    with pytest.raises(ValidationError, match="names a stage not there"):
        clean(STAGES, (Move("new", "nowhere"),))
    with pytest.raises(ValidationError, match="only one timed move"):
        clean(
            STAGES,
            (
                Move("working", "waiting", after=Timer(2, "days")),
                Move("working", "closed", after=Timer(3, "days")),
            ),
        )
    with pytest.raises(ValidationError, match="no timed move leaves"):
        clean(STAGES, (Move("closed", "working", after=Timer(1, "days")),))
    with pytest.raises(ValidationError, match="1 hour to 365 days"):
        clean(STAGES, (Move("working", "waiting", after=Timer(366, "days")),))
    timed = clean(STAGES, (Move("working", "waiting", frozenset(), after=Timer(1, "hours")),))
    assert timed.moves[0].by == frozenset({"timer"})
    # A timed move's target is not removed or switched off: a 409 with the count.
    off = tuple(replace(s, active=False) if s.key == "waiting" else s for s in STAGES)
    with pytest.raises(ConflictError, match="1 timed move goes to the stage waiting"):
        clean(off, (Move("working", "waiting", after=Timer(1, "days")),))
    fixed = replace(TICKET, fixed_stages=True)
    with pytest.raises(ValidationError, match="fixed by helpdesk"):
        clean_definition(fixed, "", STAGES[:4], ())


async def test_the_default_is_installed_once_and_a_draft_is_approved() -> None:
    rig = Rig()
    first = await rig.service.current(TENANT, "ticket")
    again = await rig.service.current(TENANT, "ticket")
    assert first.id == again.id
    assert (first.version, first.state, first.source, first.origin) == (
        1,
        "approved",
        "default",
        "system",
    )
    assert [line.action for line in await rig.service.history(TENANT, first.id)] == ["installed"]
    record = await rig.ticket()

    draft = await rig.service.draft(TENANT, rig.person, "ticket")
    assert (draft.version, draft.state, draft.stages) == (2, "draft", first.stages)
    renamed = tuple(replace(s, label="Open") if s.key == "new" else s for s in STAGES)
    changed = await rig.service.change(TENANT, rig.person, draft.id, stages=renamed, moves=MOVES)
    assert changed.stage("new") is not None and changed.label("new") == "Open"
    with pytest.raises(PermissionDeniedError):
        await rig.service.approve(TENANT, Actor.ai_employee("helper"), draft.id)
    approved = await rig.service.approve(TENANT, rig.person, draft.id, note="New label")
    assert approved.state == "approved" and approved.approved_by == USER
    retired = await rig.service.existing(TENANT, first.id)
    assert (retired.state, retired.retire_reason) == ("retired", "replaced by version 2")
    instance = await rig.service.instance_of(TENANT, "ticket", record)
    assert (instance.definition_id, instance.definition_version) == (approved.id, 2)
    assert [v.version for v in await rig.service.versions(TENANT, first.id)] == [1, 2]
    with pytest.raises(ConflictError):
        await rig.service.change(TENANT, rig.person, approved.id, name="Again")
    # Another organization's definition is not found.
    with pytest.raises(NotFoundError):
        await rig.service.existing(OTHER, approved.id)


async def test_a_stage_that_holds_records_stays_and_an_approved_version_stays() -> None:
    rig = Rig()
    await rig.ticket()
    await rig.ticket()
    off = tuple(replace(s, active=False) if s.key == "new" else s for s in STAGES)
    off = (*off, Stage("triage", "Triage", 5, "start"))
    with pytest.raises(ConflictError, match="2 tickets are still in New"):
        await rig.service.draft(TENANT, rig.person, "ticket", stages=off, moves=MOVES)
    current = await rig.service.current(TENANT, "ticket")
    with pytest.raises(ConflictError, match="2 tickets still sit in this version"):
        await rig.service.retire(TENANT, rig.person, current.id, reason="Not used")
    with pytest.raises(ValidationError):
        await rig.service.retire(TENANT, rig.person, current.id)
    draft = await rig.service.draft(TENANT, rig.person, "ticket")
    retired = await rig.service.retire(TENANT, rig.person, draft.id)
    assert retired.state == "retired"
    with pytest.raises(ConflictError):
        await rig.service.approve(TENANT, rig.person, draft.id)
    # An AI employee proposes; it never changes or approves.
    proposed = await rig.service.draft(TENANT, Actor.ai_employee("helper"), "ticket")
    assert (proposed.origin, proposed.proposed_by) == ("employee", "helper")
    with pytest.raises(PermissionDeniedError):
        await rig.service.change(TENANT, Actor.ai_employee("helper"), proposed.id, name="X")


async def test_a_move_follows_the_definition_and_keeps_its_history() -> None:
    checks = NamedChecks("has_owner")
    rig = Rig(checks=checks)
    record = await rig.ticket()
    with pytest.raises(ConflictError, match="not yet: has_owner"):
        await rig.service.apply(TENANT, "ticket", record, "working", actor=rig.person)
    checks.failing.clear()
    with pytest.raises(ConflictError, match="a ticket that is new cannot be made closed"):
        await rig.service.apply(TENANT, "ticket", record, "closed", actor=rig.person)
    with pytest.raises(ConflictError, match="already new"):
        await rig.service.apply(TENANT, "ticket", record, "new", actor=rig.person)
    moved = await rig.service.apply(
        TENANT, "ticket", record, "working", actor=Actor.ai_employee("helper")
    )
    assert moved.instance.stage == "working" and moved.line.origin == "employee"
    with pytest.raises(ConflictError, match="an AI employee cannot move a ticket"):
        await rig.service.apply(
            TENANT, "ticket", record, "waiting", actor=Actor.ai_employee("helper")
        )
    with pytest.raises(ValidationError, match="say why"):
        await rig.service.apply(TENANT, "ticket", record, "waiting", actor=rig.person)
    with pytest.raises(ValidationError, match="at most 500"):
        await rig.service.apply(
            TENANT, "ticket", record, "waiting", actor=rig.person, reason="x" * 501
        )
    await rig.service.apply(
        TENANT, "ticket", record, "waiting", actor=rig.person, reason="  Waiting  on   them "
    )
    instance = await rig.service.instance_of(TENANT, "ticket", record)
    lines = await rig.service.moves(TENANT, instance.id)
    assert [(line.action, line.from_stage, line.to_stage) for line in lines] == [
        ("started", None, "new"),
        ("moved", "new", "working"),
        ("moved", "working", "waiting"),
    ]
    assert lines[2].reason == "Waiting on them" and lines[2].by_user == USER
    assert checks.asked[-1] == ("waiting", ())
    # The workflow routes move it too; another organization's instance is not found.
    await rig.service.move(TENANT, rig.person, instance.id, "working")
    with pytest.raises(NotFoundError):
        await rig.service.instance(OTHER, instance.id)
    with pytest.raises(NotFoundError):
        await rig.service.apply(OTHER, "ticket", record, "closed", actor=rig.person)


async def test_a_frozen_record_does_not_move_until_unfrozen() -> None:
    rig = Rig()
    record = await rig.ticket()
    instance = await rig.service.instance_of(TENANT, "ticket", record)
    with pytest.raises(ValidationError):
        await rig.service.freeze(TENANT, rig.person, instance.id, reason=" ")
    frozen = await rig.service.freeze(TENANT, rig.person, instance.id, reason="Legal hold")
    assert frozen.frozen and frozen.frozen_by == USER and frozen.frozen_at == START
    with pytest.raises(ConflictError, match="already frozen"):
        await rig.service.freeze(TENANT, rig.person, instance.id, reason="Again")
    with pytest.raises(ConflictError, match="frozen: Legal hold"):
        await rig.service.apply(TENANT, "ticket", record, "working", actor=rig.person)
    thawed = await rig.service.unfreeze(TENANT, rig.person, instance.id, reason="Cleared")
    assert not thawed.frozen and thawed.frozen_reason == ""
    with pytest.raises(ConflictError, match="not frozen"):
        await rig.service.unfreeze(TENANT, rig.person, instance.id, reason="Again")
    await rig.service.apply(TENANT, "ticket", record, "working", actor=rig.person)
    actions = [line.action for line in await rig.service.moves(TENANT, instance.id)]
    assert actions == ["started", "frozen", "unfrozen", "moved"]


async def test_an_owner_that_keeps_the_stage_is_followed_and_moves_its_own_records() -> None:
    owned = replace(TICKET, record_type="owned", owner_moves=True)
    rig = Rig(owned)
    record = uuid4()
    # A record older than the runtime starts where its owner has it, then moves.
    moved = await rig.service.apply(
        TENANT, "owned", record, "working", actor=rig.person, current="new", checks=NamedChecks()
    )
    assert (moved.instance.source, moved.instance.stage, moved.synced) == (
        "backfill",
        "working",
        False,
    )
    # Out of step with its owner's record: put back in step with a line first.
    synced = await rig.service.apply(
        TENANT, "owned", record, "working", actor=rig.person, current="waiting"
    )
    assert synced.synced and synced.instance.stage == "working"
    lines = await rig.service.moves(TENANT, synced.instance.id)
    assert [(line.action, line.origin) for line in lines] == [
        ("started", "system"),
        ("moved", "person"),
        ("synced", "system"),
        ("moved", "person"),
    ]
    # The workflow routes never move it: its owner does.
    with pytest.raises(ConflictError, match="moved by helpdesk"):
        await rig.service.move(TENANT, rig.person, synced.instance.id, "waiting")
    # A move that names checks with no check port connected is refused, never passed.
    with pytest.raises(ConflictError, match="not connected"):
        await rig.service.apply(
            TENANT, "owned", uuid4(), "working", actor=rig.person, current="new"
        )


async def test_timed_moves_run_once_and_never_for_a_frozen_record() -> None:
    timed = DefinitionSpec(
        "Tickets",
        STAGES,
        (
            *MOVES[:1],
            Move("working", "waiting", frozenset({"person"}), True, (), Timer(2, "days")),
            *MOVES[2:],
        ),
    )
    rig = Rig(replace(TICKET, default=timed))
    first = await rig.ticket()
    second = await rig.ticket()
    for record in (first, second):
        await rig.service.apply(TENANT, "ticket", record, "working", actor=rig.person)
    second_id = (await rig.service.instance_of(TENANT, "ticket", second)).id
    await rig.service.freeze(TENANT, rig.person, second_id, reason="Hold")
    rig.clock.now = START + timedelta(days=1)
    assert await rig.service.due(TENANT) == []
    rig.clock.now = START + timedelta(days=2, minutes=1)
    due = await rig.service.due(TENANT)
    assert [d.record_id for d in due] == [first]
    run = await rig.service.run_timers(TENANT)
    assert (run.moved, run.refused) == (1, 0)
    instance = await rig.service.instance_of(TENANT, "ticket", first)
    assert instance.stage == "waiting"
    line = (await rig.service.moves(TENANT, instance.id))[-1]
    assert (line.origin, line.reason) == ("timer", "after 2 days in Working")
    # Idempotent: nothing is due again, and a stale due item is skipped.
    assert (await rig.service.run_timers(TENANT)).moved == 0
    assert await rig.service.run_due(TENANT, due[0]) is False


async def test_a_timer_asks_an_owner_that_keeps_the_stage() -> None:
    owned = RecordKind(
        owner="helpdesk",
        record_type="owned",
        noun="ticket",
        default=DefinitionSpec(
            "Owned",
            STAGES,
            (Move("new", "working", frozenset({"person"}), after=Timer(3, "hours")),),
        ),
        owner_moves=True,
    )
    rig = Rig(owned)
    record = uuid4()
    await rig.service.start(TENANT, "owned", record, "new", rig.person)
    rig.clock.now = START + timedelta(hours=3)
    run = await rig.service.run_timers(TENANT)
    assert run.moved == 1
    assert rig.mover.asked == [(record, "new", "working", "after 3 hours in New")]
