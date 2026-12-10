"""A process block that runs a browser agent follows the step's level (owner decision,
1 Dec 2026): Shadow records only, Suggest waits for a person to press Run, Automatic runs
alone but only an approved, switched-on version; otherwise it waits, with the reason."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import replace
from typing import Any
from uuid import UUID

import pytest

from connect.modules.intake.application.ports import AgentBlockRun
from connect.modules.intake.domain.case import Case, Resolution, action_key
from connect.modules.intake.domain.process import (
    AGENT_ASK,
    AGENT_SHADOW,
    AgentStanding,
    Applied,
    agent_gate,
    process_of,
)
from connect.modules.intake.domain.process import (
    TEMPLATE_BY_KEY as PROCESS_TEMPLATES,
)
from connect.modules.intake.domain.workflow import Autonomy
from connect.modules.intake.tests.fakes import TENANT, USER, World, all_at

AGENT_ID = "11111111-2222-3333-4444-555555555555"
BLOCK = {
    "key": "run_sns",
    "label": "Check myCGS",
    "kind": "browser_agent",
    "attach": "before",
    "stage": "eligibility",
    "agent_id": AGENT_ID,
    "agent_name": "myCGS Same or Similar",
    "agent_inputs": [{"name": "member.mbi", "to": "member_id"}],
    "agent_outputs": [{"name": "row.hcpcs", "to": "note"}],
}


class FakeAgents:
    """`ProcessAgents` that never reaches a website: it counts runs."""

    def __init__(
        self, standing: AgentStanding | None = None, outcome: AgentBlockRun | None = None
    ) -> None:
        self.standing_is = standing or AgentStanding(approved=3, enabled=True)
        self.outcome = outcome or AgentBlockRun("done", run_id="abcdef12-run", version=3)
        self.runs: list[dict[str, str]] = []

    async def standing(self, tenant_id: UUID, agent_id: UUID) -> AgentStanding:
        assert agent_id == UUID(AGENT_ID)
        return self.standing_is

    async def run(
        self, tenant_id: UUID, agent_id: UUID, *, case_id: UUID, inputs: Mapping[str, str]
    ) -> AgentBlockRun:
        self.runs.append(dict(inputs))
        return self.outcome


def _body(*, writes: bool = False) -> dict[str, Any]:
    body = copy.deepcopy(dict(PROCESS_TEMPLATES["standard"].body))
    body["custom_steps"] = [{**BLOCK, "agent_writes": writes}]
    return body


def _world(level: Autonomy, agents: FakeAgents | None, *, writes: bool = False) -> World:
    world = World()
    world.set_settings(autonomy=all_at("automatic", eligibility_checker=level))
    world.engine._outside = replace(world.outside, process_agents=agents)  # pyright: ignore[reportPrivateUsage]
    world.approve_process(_body(writes=writes))
    return world


def _choices(world: World, case: Case) -> list[str]:
    return [choice.key for choice in world.open_item(case).choices]


# ---- the gate, in plain words ---------------------------------------------------------


def test_the_gate_follows_the_level_through_may() -> None:
    approved = AgentStanding(approved=3, enabled=True)
    assert agent_gate("shadow", approved).gate == "record"
    assert agent_gate("shadow", approved).words == AGENT_SHADOW
    assert agent_gate("suggest", approved).gate == "ask"
    assert agent_gate("suggest", approved).words == AGENT_ASK
    found = agent_gate("automatic", approved)
    assert (found.gate, found.words) == ("run", "Runs by itself (approved v3)")


@pytest.mark.parametrize(
    ("standing", "reason"),
    [
        (AgentStanding(), "no version of this agent is approved"),
        (AgentStanding(approved=2, enabled=False), "the approved version 2 is switched off"),
        (None, "browser agents are not switched on here"),
    ],
)
def test_automatic_without_an_approved_version_waits_with_the_reason(
    standing: AgentStanding | None, reason: str
) -> None:
    found = agent_gate("automatic", standing)
    assert (found.gate, found.reason) == ("ask", reason)
    assert found.words == f"{AGENT_ASK}: {reason}"


# ---- the engine ---------------------------------------------------------------------


async def test_shadow_never_runs_the_agent_and_records_what_it_would_have_done() -> None:
    agents = FakeAgents()
    world = _world("shadow", agents)
    case = await world.one()
    assert agents.runs == []
    assert "process:custom:run_sns" in case.marks
    assert any(
        line.startswith('Shadow: the browser agent "myCGS Same or Similar" runs')
        and "nothing was run" in line
        for line in world.said(case)
    )


async def test_suggest_waits_for_a_person_to_press_run_then_runs_once() -> None:
    agents = FakeAgents()
    world = _world("suggest", agents)
    case = await world.one()
    assert agents.runs == []
    assert (case.stage, case.reason, case.custom_step) == ("eligibility", "custom_step", "run_sns")
    assert _choices(world, case)[:3] == ["run", "done", "skip"]
    item = world.open_item(case)
    case = await world.engine.resolve(TENANT, item.id, Resolution("run"), by=USER)
    assert agents.runs == [{"member.mbi": case.value("member_id")}]
    assert "process:custom:run_sns" in case.marks
    assert any("version 3 after a person pressed Run" in line for line in world.said(case))
    found = await world.store.get_action(TENANT, action_key(case.id, "process_agent:run_sns"))
    assert found is not None and found.state == "confirmed"


async def test_automatic_runs_an_approved_agent_by_itself_once() -> None:
    agents = FakeAgents()
    world = _world("automatic", agents)
    case = await world.one()
    assert len(agents.runs) == 1
    assert case.custom_step == "" and "process:custom:run_sns" in case.marks
    assert any("version 3 by itself (run abcdef12)" in line for line in world.said(case))
    # Back at the block (as after a retry), the run already done is not repeated.
    process = process_of(_body())
    applied = Applied(process, rule_set_id=str(world.store.process_sets[0].id), version=1)
    again = await world.engine._agent_block(  # pyright: ignore[reportPrivateUsage]
        replace(case, stage="eligibility"),
        process.custom_steps[0],
        applied,
        world.store.agents[TENANT].settings,
    )
    assert again is None and len(agents.runs) == 1


async def test_automatic_with_an_unapproved_agent_falls_back_to_suggest_with_the_reason() -> None:
    agents = FakeAgents(standing=AgentStanding())
    world = _world("automatic", agents)
    case = await world.one()
    assert agents.runs == []
    assert (case.reason, case.custom_step) == ("custom_step", "run_sns")
    detail = world.open_item(case).detail
    assert "It did not run by itself: no version of this agent is approved." in detail
    assert _choices(world, case)[0] == "run"


async def test_a_run_that_may_have_saved_is_never_run_again_blindly() -> None:
    agents = FakeAgents(outcome=AgentBlockRun("unknown", run_id="r", problem="Timed out"))
    world = _world("automatic", agents, writes=True)
    case = await world.one()
    assert len(agents.runs) == 1
    assert "run" not in _choices(world, case)
    assert "may have saved" in world.open_item(case).detail


async def test_without_browser_agents_an_automatic_block_waits_for_a_person() -> None:
    world = _world("automatic", None)
    case = await world.one()
    assert (case.reason, case.custom_step) == ("custom_step", "run_sns")
    assert "browser agents are not switched on here" in world.open_item(case).detail
