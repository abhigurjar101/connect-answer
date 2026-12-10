"""Stage messages and the running-workflow viewer, in memory, with an invented record kind
("ticket"): a rule prepares a message when a record enters its stage, waiting for a person
by default; "send automatically" only by a person who approves workflows; a person sends
(with changed words) or turns down, once; a refused send is a problem; the worker sends
what a rule sends automatically; browsing by running, paused and finished; the steps,
waits, pausing, resuming and cancelling, each in the audit log. All names are invented."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.workflows.application.messages import DEFAULT_WORDS, StageMessageService
from connect.modules.workflows.application.service import WorkflowService
from connect.modules.workflows.domain.messages import clean_body, fill
from connect.modules.workflows.domain.workflows import (
    Actor,
    DefinitionSpec,
    Move,
    RecordKind,
    Stage,
    Timer,
    steps_of,
    waits_of,
)
from connect.modules.workflows.tests.fakes import (
    FakeSender,
    MemoryAudit,
    MemoryStageMessageStore,
    MemoryWorkflowStore,
)
from connect.platform.common.errors import (
    ConflictError,
    PermissionDeniedError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
BOSS = UUID("44444444-4444-4444-8444-444444444444")
START = datetime(2026, 12, 3, 9, tzinfo=UTC)

STAGES = (
    Stage("new", "New", 0, "start"),
    Stage("working", "Working", 10, "working"),
    Stage("closed", "Closed", 20, "done"),
    Stage("dropped", "Dropped", 30, "cancelled"),
)
MOVES = (
    Move("new", "working", frozenset({"person"}), after=Timer(2, "days")),
    Move("working", "closed", frozenset({"person"})),
    Move("new", "dropped", frozenset({"person"})),
    Move("working", "dropped", frozenset({"person"})),
)
TICKET = RecordKind(
    owner="helpdesk",
    record_type="ticket",
    noun="ticket",
    default=DefinitionSpec("T", STAGES, MOVES),
)
OWNED = RecordKind(
    owner="shop",
    record_type="parcel",
    noun="parcel",
    default=DefinitionSpec("P", STAGES, MOVES),
    owner_moves=True,
)


class Rig:
    def __init__(self, sender: FakeSender | None = None) -> None:
        self.now = START
        self.store = MemoryWorkflowStore()
        self.messages_store = MemoryStageMessageStore()
        self.sender = sender or FakeSender()
        self.audit = MemoryAudit()
        self.messages = StageMessageService(
            self.messages_store,
            self.store,
            (TICKET, OWNED),
            self.sender,
            audit=self.audit,
            now=lambda: self.now,
        )
        self.workflows = WorkflowService(
            self.store,
            (TICKET, OWNED),
            now=lambda: self.now,
            hook=self.messages,
            audit=self.audit,
        )

    async def ticket(self, kind: str = "ticket") -> UUID:
        record = uuid4()
        instance = await self.workflows.start(TENANT, kind, record, "new", Actor.person(USER))
        return instance.id

    async def move(self, instance_id: UUID, to: str) -> None:
        await self.workflows.move(TENANT, Actor.person(USER), instance_id, to)


def test_the_words_take_only_the_stage_fields() -> None:
    assert fill("Your {record} is {stage}", {"record": "ticket", "stage": "Working"}) == (
        "Your ticket is Working"
    )
    with pytest.raises(ValidationError, match="first_name"):
        clean_body("Hello {first_name}")


async def test_a_rule_prepares_a_message_that_waits_for_a_person() -> None:
    rig = Rig()
    rule = await rig.messages.add_rule(
        TENANT,
        BOSS,
        record_type="ticket",
        stage="working",
        channel="text",
        body="Your {record} moved from {previous_stage} to {stage}.",
    )
    assert rule.send_automatically is False and rule.name == "a text when Working"
    run = await rig.ticket()
    await rig.move(run, "working")
    found, total = await rig.messages.messages(TENANT, status="waiting")
    assert total == 1
    assert found[0].body == "Your ticket moved from New to Working."
    assert rig.sender.sent == []
    sent = await rig.messages.send(TENANT, USER, found[0].id, body="Changed words.")
    assert (sent.status, sent.body, sent.decided_by) == ("sent", "Changed words.", USER)
    assert rig.sender.sent[0][1] == USER
    with pytest.raises(ConflictError):
        await rig.messages.send(TENANT, USER, found[0].id)
    assert "workflows.stage_message.sent" in rig.audit.actions


async def test_without_words_the_organization_template_or_the_default_is_used() -> None:
    rig = Rig(FakeSender(template="Now {stage}."))
    await rig.messages.add_rule(
        TENANT, BOSS, record_type="ticket", stage="working", channel="email"
    )
    await rig.messages.add_rule(
        TENANT, BOSS, record_type="ticket", stage="closed", channel="note", name="Closing note"
    )
    run = await rig.ticket()
    await rig.move(run, "working")
    rig.sender.template = ""
    await rig.move(run, "closed")
    found, _ = await rig.messages.messages(TENANT)
    assert sorted(m.body for m in found) == sorted(
        ["Now Working.", fill(DEFAULT_WORDS, {"record": "ticket", "stage": "Closed"})]
    )


async def test_sending_automatically_needs_a_person_who_approves() -> None:
    rig = Rig()
    with pytest.raises(PermissionDeniedError):
        await rig.messages.add_rule(
            TENANT,
            USER,
            record_type="ticket",
            stage="working",
            channel="text",
            send_automatically=True,
        )
    rule = await rig.messages.add_rule(
        TENANT,
        BOSS,
        record_type="ticket",
        stage="working",
        channel="text",
        send_automatically=True,
        may_automate=True,
    )
    assert rule.automatic_by == BOSS
    with pytest.raises(PermissionDeniedError):
        await rig.messages.change_rule(TENANT, USER, rule.id, body="Other words")
    run = await rig.ticket()
    await rig.move(run, "working")
    queued, _ = await rig.messages.messages(TENANT, status="queued")
    assert len(queued) == 1 and rig.sender.sent == []
    assert await rig.messages.send_queued(TENANT) == 1
    assert rig.sender.sent[0][1] == BOSS
    lines = await rig.messages.rule_history(TENANT, rule.id)
    assert [x.action for x in lines] == ["created", "automatic_on"]
    off = await rig.messages.change_rule(
        TENANT, BOSS, rule.id, send_automatically=False, may_automate=True
    )
    assert off.automatic_by is None
    # Now anyone who writes rules may change it.
    await rig.messages.change_rule(TENANT, USER, rule.id, body="New words")


async def test_a_queued_message_whose_rule_was_switched_off_waits_for_a_person() -> None:
    rig = Rig()
    rule = await rig.messages.add_rule(
        TENANT,
        BOSS,
        record_type="ticket",
        stage="working",
        channel="text",
        send_automatically=True,
        may_automate=True,
    )
    await rig.move(await rig.ticket(), "working")
    await rig.messages.change_rule(TENANT, BOSS, rule.id, active=False, may_automate=True)
    await rig.messages.send_queued(TENANT)
    waiting, _ = await rig.messages.messages(TENANT, status="waiting")
    assert len(waiting) == 1 and rig.sender.sent == []


async def test_a_refused_send_is_kept_with_a_problem_on_the_run() -> None:
    rig = Rig(FakeSender("text"))
    await rig.messages.add_rule(TENANT, BOSS, record_type="ticket", stage="working", channel="text")
    run = await rig.ticket()
    await rig.move(run, "working")
    found, _ = await rig.messages.messages(TENANT)
    done = await rig.messages.send(TENANT, USER, found[0].id)
    assert done.status == "not_sent" and "agreed" in done.problem
    problems = await rig.messages.problems(TENANT, run)
    assert [p.kind for p in problems] == ["message_not_sent"]


async def test_turning_down_needs_a_reason_and_happens_once() -> None:
    rig = Rig()
    await rig.messages.add_rule(TENANT, BOSS, record_type="ticket", stage="working", channel="text")
    await rig.move(await rig.ticket(), "working")
    found, _ = await rig.messages.messages(TENANT)
    with pytest.raises(ValidationError):
        await rig.messages.turn_down(TENANT, USER, found[0].id, reason=" ")
    done = await rig.messages.turn_down(TENANT, USER, found[0].id, reason="Told them by phone")
    assert done.status == "turned_down"
    with pytest.raises(ConflictError):
        await rig.messages.turn_down(TENANT, USER, found[0].id, reason="Again")


async def test_a_rule_names_a_stage_of_the_workflow() -> None:
    rig = Rig()
    with pytest.raises(ValidationError):
        await rig.messages.add_rule(
            TENANT, BOSS, record_type="ticket", stage="nowhere", channel="text"
        )
    with pytest.raises(ValidationError):
        await rig.messages.add_rule(TENANT, BOSS, record_type="ticket", stage="new", channel="fax")


async def test_runs_are_browsed_by_running_paused_and_finished() -> None:
    rig = Rig()
    running = await rig.ticket()
    paused = await rig.ticket()
    done = await rig.ticket()
    await rig.workflows.freeze(TENANT, Actor.person(USER), paused, reason="Waiting on a call")
    await rig.move(done, "working")
    await rig.move(done, "closed")

    async def ids(status: str | None) -> set[UUID]:
        found, _ = await rig.workflows.browse(TENANT, status=status)  # type: ignore[arg-type]
        return {i.id for i in found}

    assert await ids("running") == {running}
    assert await ids("paused") == {paused}
    assert await ids("finished") == {done}
    assert await ids(None) == {running, paused, done}


async def test_the_steps_and_waits_of_a_run() -> None:
    rig = Rig()
    run = await rig.ticket()
    instance = await rig.workflows.instance(TENANT, run)
    definition = await rig.workflows.definition_of(TENANT, instance)
    waits = waits_of(definition, instance)
    assert [(w.to_stage, w.due_at) for w in waits] == [("working", START + timedelta(days=2))]
    rig.now = START + timedelta(hours=1)
    await rig.move(run, "working")
    instance = await rig.workflows.instance(TENANT, run)
    steps = steps_of(definition, instance, await rig.workflows.moves(TENANT, run))
    assert [(s.key, s.state) for s in steps] == [
        ("new", "passed"),
        ("working", "current"),
        ("closed", "ahead"),
        ("dropped", "ahead"),
    ]


async def test_pause_resume_and_cancel_are_audited() -> None:
    rig = Rig()
    run = await rig.ticket()
    actor = Actor.person(USER)
    await rig.workflows.freeze(TENANT, actor, run, reason="Hold")
    await rig.workflows.unfreeze(TENANT, actor, run, reason="Go")
    with pytest.raises(ValidationError):
        await rig.workflows.cancel(TENANT, actor, run, reason="")
    applied = await rig.workflows.cancel(TENANT, actor, run, reason="Asked to stop")
    assert applied.instance.stage == "dropped"
    assert rig.audit.actions == [
        "workflows.instance.paused",
        "workflows.instance.resumed",
        "workflows.instance.cancelled",
    ]
    with pytest.raises(ConflictError):
        await rig.workflows.cancel(TENANT, actor, run, reason="Again")


async def test_an_owner_s_record_is_cancelled_on_its_own_screen() -> None:
    rig = Rig()
    run = await rig.ticket("parcel")
    instance = await rig.workflows.instance(TENANT, run)
    definition = await rig.workflows.definition_of(TENANT, instance)
    assert rig.workflows.cancel_target(instance, definition) is None
    with pytest.raises(ConflictError, match="own screen"):
        await rig.workflows.cancel(TENANT, Actor.person(USER), run, reason="Stop")
