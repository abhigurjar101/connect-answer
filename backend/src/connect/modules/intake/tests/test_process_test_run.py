"""A test run of a process on one fax (design review item 5): each card says what it would
do, and nothing is sent, saved or run. A browser block on a website whose terms forbid
robots never runs by itself (item 4). History can restore a version as a new draft
(item 6). All data is invented."""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, NoReturn
from uuid import UUID

import pytest

from connect.modules.intake.application.desk import Actor as DeskActor
from connect.modules.intake.application.ports import AgentBlockRun
from connect.modules.intake.application.process_desk import ProcessDesk
from connect.modules.intake.domain.connections import robots_forbidden
from connect.modules.intake.domain.process import (
    AGENT_ASK,
    PROCESS_RULE_KIND,
    TEMPLATE_BY_KEY,
    AgentStanding,
    agent_gate,
    process_of,
)
from connect.modules.intake.domain.process_trace import TraceInput, trace
from connect.modules.intake.domain.workflow import Settings
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World, all_at
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.tests.fakes import MemoryRuleStore
from connect.platform.common.errors import PermissionDeniedError, ValidationError

AGENT_ID = "11111111-2222-3333-4444-555555555555"
OWNER = DeskActor(user_id=USER, administrator=True)
MEMBER = DeskActor(user_id=USER, administrator=False)


def _body(**parts: Any) -> dict[str, Any]:
    body = copy.deepcopy(dict(TEMPLATE_BY_KEY["standard"].body))
    body.update(parts)
    return body


BLOCKS: list[dict[str, Any]] = [
    {
        "key": "check_mycgs",
        "label": "Check myCGS",
        "kind": "browser_agent",
        "attach": "before",
        "stage": "eligibility",
        "agent_id": AGENT_ID,
        "agent_name": "myCGS Same or Similar",
        "agent_inputs": [{"name": "member.mbi", "to": "member_id"}],
        "agent_outputs": [{"name": "row.hcpcs", "to": "note"}],
    },
    {
        "key": "tell",
        "label": "Tell the patient",
        "kind": "message",
        "attach": "after",
        "stage": "qualify",
        "template": "order_received",
    },
    {
        "key": "call_payer",
        "label": "Call the payer",
        "kind": "voice_call",
        "attach": "before",
        "stage": "authorization",
        "voice_purpose": "payer_benefits",
    },
    {
        "key": "pause",
        "label": "Give the doctor a day",
        "kind": "wait",
        "attach": "after",
        "stage": "eligibility",
        "wait_hours": 24,
    },
    {
        "key": "only_rs",
        "label": "Resupply check",
        "kind": "person_task",
        "attach": "before",
        "stage": "review",
        "when": {"all": [{"fact": "order.type", "op": "is", "value": "RS"}]},
    },
]
RULES: list[dict[str, Any]] = [
    {
        "key": "skip_ss",
        "name": "No Same or Similar for this payer",
        "at": "entering",
        "step": "same_similar",
        "when": {"all": [{"fact": "payer.id", "op": "is", "value": "SHP01"}]},
        "then": [{"kind": "skip_step"}],
    },
    {
        "key": "stop_other",
        "name": "Check other payers",
        "at": "entering",
        "step": "authorization",
        "when": {"all": [{"fact": "payer.id", "op": "is", "value": "OTHER"}]},
        "then": [{"kind": "stop_for_person", "reason": "Check the payer"}],
    },
]


def _card(cards: Any, key: str) -> Any:
    return next(card for card in cards if card.key == key)


# ---- the trace, card by card ---------------------------------------------------------


def test_each_card_says_what_it_would_do_with_the_values_read() -> None:
    process = process_of(_body(custom_steps=BLOCKS, rules=RULES))
    found = trace(
        process,
        Settings(autonomy=all_at("automatic")),
        TraceInput(
            facts={"payer.id": "SHP01", "patient.is_new": False, "patient.consents_text": True},
            values=[("member_id", "ZZT0001234")],
            pages=[("Prescription", (1,)), ("Study or test result", (2,))],
            agents={AGENT_ID: AgentStanding(approved=3, enabled=True)},
        ),
    )
    keys = [card.key for card in found.cards]
    assert keys[:4] == ["fixed:sort", "fixed:read", "fixed:patient", "fixed:order"]
    # Blocks sit where the editor's flow shows them.
    assert keys.index("custom:tell") == keys.index("step:qualify") + 1
    assert keys.index("custom:check_mycgs") == keys.index("step:eligibility") - 1
    assert "Prescription: page 1" in _card(found.cards, "fixed:sort").lines
    assert any(line.endswith(": ZZT0001234") for line in _card(found.cards, "fixed:read").lines)
    skipped = _card(found.cards, "step:same_similar")
    assert skipped.outcome == "skipped"
    assert any("rule 'No Same or Similar for this payer' holds" in line for line in skipped.lines)
    authorization = _card(found.cards, "step:authorization")
    assert authorization.outcome == "runs"
    assert any("'Check other payers' does not hold" in line for line in authorization.lines)
    agent = _card(found.cards, "custom:check_mycgs")
    assert agent.outcome == "runs"
    assert any("member.mbi = ZZT0001234" in line for line in agent.lines)
    assert "Not run: this is a test run." in agent.lines
    message = _card(found.cards, "custom:tell")
    assert message.outcome == "runs" and "Would send the patient" in message.lines[0]
    assert "Opens a task for a person" in _card(found.cards, "custom:call_payer").lines[0]
    assert _card(found.cards, "custom:pause").lines == ("Would wait 24 hours, then go on.",)
    assert _card(found.cards, "custom:only_rs").outcome == "not_met"
    assert found.unknown_facts == ("order.type",)


def test_a_stop_rule_and_shadow_are_said_honestly() -> None:
    process = process_of(_body(custom_steps=BLOCKS, rules=RULES))
    found = trace(
        process,
        Settings(autonomy=all_at("shadow")),
        TraceInput(facts={"payer.id": "OTHER", "patient.is_new": True}),
    )
    assert _card(found.cards, "step:authorization").outcome == "stops"
    assert _card(found.cards, "custom:check_mycgs").outcome == "noted"
    assert _card(found.cards, "custom:call_payer").outcome == "noted"
    assert _card(found.cards, "custom:tell").outcome == "noted"


# ---- a website whose terms forbid robots ---------------------------------------------


def test_a_website_whose_terms_forbid_robots_never_runs_by_itself() -> None:
    words = "myCGS's terms forbid robots without written permission"
    assert robots_forbidden("mycgs") == words
    assert robots_forbidden("noridian") and robots_forbidden("parachute")
    assert robots_forbidden("bonafide") == "" and robots_forbidden("other") == ""
    standing = AgentStanding(approved=3, enabled=True, forbidden=robots_forbidden("mycgs"))
    found = agent_gate("automatic", standing)
    assert found.gate == "ask"
    assert found.words == f"{AGENT_ASK}: {words}"
    assert agent_gate("shadow", standing).gate == "record"


def test_confirmed_written_permission_lets_the_usual_levels_apply() -> None:
    for site in ("mycgs", "noridian", "parachute"):
        assert robots_forbidden(site, permitted=True) == ""
    standing = AgentStanding(
        approved=3, enabled=True, forbidden=robots_forbidden("mycgs", permitted=True)
    )
    assert agent_gate("automatic", standing).gate == "run"
    assert agent_gate("suggest", standing).gate == "ask"
    assert agent_gate("shadow", standing).gate == "record"


# ---- the dry run on the engine: nothing is written or sent ---------------------------


class CountingAgents:
    """`ProcessAgents` that never reaches a website: it counts runs."""

    def __init__(self) -> None:
        self.runs: list[Mapping[str, str]] = []

    async def standing(self, tenant_id: UUID, agent_id: UUID) -> AgentStanding:
        return AgentStanding(approved=3, enabled=True)

    async def run(
        self, tenant_id: UUID, agent_id: UUID, *, case_id: UUID, inputs: Mapping[str, str]
    ) -> AgentBlockRun:
        self.runs.append(dict(inputs))
        return AgentBlockRun("done", run_id="run-1", version=3)


WRITES = (
    "add_",
    "save_",
    "put",
    "mark_",
    "replace_",
    "set_",
    "lock_",
    "next_number",
    "repoint_",
    "dismiss_",
    "clear_",
    "fill_",
    "send",
    "record",
)


def _refuse(what: str) -> Callable[..., NoReturn]:
    def refused(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError(f"a test run wrote or sent: {what}")

    return refused


def _forbid_writes(world: World) -> None:
    """Every way to write or send fails the test from here on."""
    for target in (world.store, world.files, world.outbox, world.store.messaging_rows):
        for name in dir(target):
            if name.startswith("_") or not name.startswith(WRITES):
                continue
            if callable(getattr(target, name)):
                setattr(target, name, _refuse(f"{type(target).__name__}.{name}"))


def _snapshot(world: World) -> tuple[Any, ...]:
    store = world.store
    return (
        copy.deepcopy(store.cases),
        copy.deepcopy(store.faxes),
        copy.deepcopy(store.orders),
        copy.deepcopy(store.needs),
        len(store.log),
        copy.deepcopy(store.actions),
        copy.deepcopy(store.messaging_rows.rows),
        sorted(world.files.data),
        dict(world.outbox.sent),
        len(store.process_sets),
    )


async def _ready() -> tuple[World, CountingAgents, UUID, UUID]:
    agents = CountingAgents()
    world = World()
    world.set_settings(autonomy=all_at("automatic"))
    world.engine._outside = replace(world.outside, process_agents=agents)  # pyright: ignore[reportPrivateUsage]
    case = await world.one()
    draft = world.approve_process(_body(custom_steps=BLOCKS, rules=RULES), name="Trial")
    return world, agents, case.fax_id, draft.id


async def test_a_test_run_on_a_past_fax_writes_and_sends_nothing() -> None:
    world, agents, fax_id, process_id = await _ready()
    before = _snapshot(world)
    _forbid_writes(world)
    with pytest.raises(AssertionError, match="wrote or sent"):
        await world.files.put(key="x", data=b"", content_type="text/plain")
    with pytest.raises(AssertionError, match="wrote or sent"):
        await world.store.add_activity(world.store.log[0])
    desk = ProcessDesk(world.store, world.engine)
    run = await desk.test_run(TENANT, OWNER, process_id, fax_id=fax_id)
    assert _snapshot(world) == before
    assert agents.runs == []
    assert run.case_id is not None and run.source.startswith("IN-")
    agent = _card(run.trace.cards, "custom:check_mycgs")
    assert agent.outcome == "runs" and "Not run: this is a test run." in agent.lines
    assert any("member.mbi = ZZT0001234" in line for line in agent.lines)
    assert any("sends nothing and saves nothing" in note for note in run.trace.notes)


async def test_a_test_run_tries_the_unsaved_body_and_a_sample_without_keeping_it() -> None:
    world, agents, _, process_id = await _ready()
    before = _snapshot(world)
    _forbid_writes(world)
    desk = ProcessDesk(world.store, world.engine)
    body = _body(custom_steps=[BLOCKS[3]], rules=[])
    run = await desk.test_run(
        TENANT, OWNER, process_id, body=body, sample=(CPAP_FAX.encode(), "text/plain")
    )
    assert _snapshot(world) == before and agents.runs == []
    assert [c.key for c in run.trace.cards if c.kind == "block"] == ["custom:pause"]
    assert any("ZZT0001234" in line for line in _card(run.trace.cards, "fixed:read").lines)
    assert "not kept" in run.source


async def test_a_test_run_is_for_an_owner_or_admin_and_needs_one_fax() -> None:
    world, _, fax_id, process_id = await _ready()
    desk = ProcessDesk(world.store, world.engine)
    with pytest.raises(PermissionDeniedError):
        await desk.test_run(TENANT, MEMBER, process_id, fax_id=fax_id)
    with pytest.raises(ValidationError):
        await desk.test_run(TENANT, OWNER, process_id)
    with pytest.raises(ValidationError):
        await desk.test_run(TENANT, OWNER, process_id, body={"steps": "no"}, fax_id=fax_id)


# ---- restore a version as a draft ----------------------------------------------------


async def test_restoring_a_version_makes_a_new_draft_and_changes_nothing_else() -> None:
    clock = datetime(2026, 12, 2, 12, tzinfo=UTC)
    rules = RuleService(MemoryRuleStore(), (PROCESS_RULE_KIND,), now=lambda: clock)
    world = World()
    old = world.approve_process(_body(rules=RULES), {"payer_id": "SHP01"}, name="Resupply")
    desk = ProcessDesk(world.store, world.engine, rules=rules)
    view = await desk.restore(TENANT, OWNER, old.id)
    made = view.rule_set
    assert (made.state, made.name, dict(made.scope)) == ("draft", "Resupply", {"payer_id": "SHP01"})
    assert made.body == old.body and made.note == f"Restored from version {old.version}"
    assert view.checked.ok
    assert old.state == "approved"
    with pytest.raises(PermissionDeniedError):
        await desk.restore(TENANT, MEMBER, old.id)
