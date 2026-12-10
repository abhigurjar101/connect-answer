# pyright: reportPrivateUsage=false
"""Strategy (Level 2) and results, in memory: from one sentence and a list Sam proposes a
plan that is checked strictly, lands held on the same review page with AI-written emails,
and sends nothing until approved; a goal alone asks only for the list; and "What we
noticed" counts replies, positive replies and booking clicks with their sample sizes."""

import json
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest

from connect.modules.outreach.application.campaign_intake import Material
from connect.modules.outreach.domain.insights import MIN_SAMPLE, StepStats, insights
from connect.modules.outreach.domain.materials import Person
from connect.modules.outreach.domain.plan import AI_HOLD
from connect.modules.outreach.domain.replies import Reply
from connect.modules.outreach.domain.strategy import (
    OTHERS,
    OTHERS_HOLD,
    Audience,
    list_profile,
    parse_strategy,
    segment,
)
from connect.modules.outreach.domain.tracking import Event
from connect.modules.outreach.tests.fakes import OWNER, TENANT, FakeWriter, World
from connect.modules.outreach.tests.test_campaigns import _drafts, _launched, _passes, _world
from connect.modules.outreach.tests.test_conversations import _first_sends, _live
from connect.platform.common.errors import ValidationError

GOAL = "Book meetings with hospital nursing and finance leaders about our DME review."

LIST = (
    "name,email,title,organization\n"
    "Ana Ruiz,ana.ruiz@hospital-101.example.org,Director of Nursing,Example General 101\n"
    "Ben Cole,ben.cole@hospital-102.example.org,Chief Nursing Officer,Example General 102\n"
    "Cy Dunn,cy.dunn@hospital-103.example.org,Nursing Manager,Example General 103\n"
    "Di Fox,di.fox@hospital-104.example.org,CFO,Example General 104\n"
    "Ed Gray,ed.gray@hospital-105.example.org,VP Finance,Example General 105\n"
    "Flo Hart,flo.hart@hospital-106.example.org,Front Desk,Example General 106\n"
)


def _strategy(**changes: object) -> str:
    plan: dict[str, object] = {
        "purpose": "sales",
        "summary": "Two short series: one for nursing leaders, one for finance leaders.",
        "audiences": [
            {
                "name": "Nursing leaders",
                "field": "title",
                "contains": ["nurs"],
                "value": "A free review of how their DME program supports patients.",
                "facts": [1],
            },
            {
                "name": "Finance leaders",
                "field": "title",
                "contains": ["cfo", "finance"],
                "value": "A clear view of what their DME program costs and earns.",
                "facts": [2],
            },
        ],
        "steps": 2,
        "delay_days": 4,
        "new_per_day": 3,
        "success_measure": "Replies and booked calls, not opens.",
    }
    plan.update(changes)
    return json.dumps(plan)


def _person(row: int, title: str) -> Person:
    return Person(
        row=row, email=f"p{row}@x.example.org", first_name="P", last_name=str(row), title=title
    )


def _writer(world: World) -> FakeWriter:
    assert isinstance(world.writer, FakeWriter)
    return world.writer


# The model's strategy, checked strictly


def test_a_strategy_is_checked_strictly_and_refused_not_repaired() -> None:
    found = parse_strategy(_strategy(), fact_count=6)
    assert [item.name for item in found.audiences] == ["Nursing leaders", "Finance leaders"]
    assert (found.steps, found.delay_days, found.new_per_day) == (2, 4, 3)
    for raw in (
        _strategy(purpose="spam"),
        _strategy(steps=9),
        _strategy(new_per_day=0),
        _strategy(extra="x"),
        _strategy(
            audiences=[
                {
                    "name": "Anyone",
                    "field": "email",
                    "contains": ["@"],
                    "value": "x",
                    "facts": [1],
                }
            ]
        ),
        _strategy(
            audiences=[
                {
                    "name": "No proof",
                    "field": "title",
                    "contains": ["cfo"],
                    "value": "x",
                    "facts": [],
                }
            ]
        ),
        "not json",
    ):
        with pytest.raises(ValidationError):
            parse_strategy(raw, fact_count=6)
    # A value must come from a fact that exists.
    with pytest.raises(ValidationError):
        parse_strategy(_strategy(), fact_count=1)


def test_code_decides_who_is_in_which_audience() -> None:
    nursing = Audience("Nursing", "title", ("nurs",), "v", (1,))
    finance = Audience("Finance", "title", ("cfo", "finance"), "v", (1,))
    people = [_person(1, "Director of Nursing"), _person(2, "CFO"), _person(3, "Front Desk")]
    grouped, others = segment(people, (nursing, finance))
    assert [[item.row for item in members] for _, members in grouped] == [[1], [2]]
    assert [item.row for item in others] == [3]
    profile = list_profile(people)
    assert "Director of Nursing (1)" in profile
    assert "@" not in profile


async def test_a_plan_from_one_sentence_and_a_list_lands_held_for_approval() -> None:
    world = await _world()
    writer = _writer(world)
    writer.answers = [_strategy()]
    materials = [Material(filename="leads.csv", data=LIST.encode())]
    proposal = await world.intake.propose(TENANT, materials, goal=GOAL)
    assert proposal.strategy
    assert [item.name for item in proposal.campaigns] == [
        "Nursing leaders",
        "Finance leaders",
        OTHERS,
    ]
    nursing, finance, others = proposal.campaigns
    assert (len(nursing.contacts), len(finance.contacts), len(others.contacts)) == (3, 2, 1)
    assert nursing.value.startswith("A free review")
    assert nursing.audience_rule == 'title contains "nurs"'
    assert (nursing.needs_draft, nursing.hold_reason, nursing.steps) == (True, AI_HOLD, 2)
    assert (others.needs_draft, others.hold_reason) == (False, OTHERS_HOLD)
    assert proposal.new_per_day == 3
    assert "nursing leaders" in proposal.summary.lower()
    assert not [item for item in proposal.questions if item.key in ("new_per_day", "delay")]
    assert len(writer.asked) == 1
    system, user = writer.asked[0]
    assert "DATA" in system and "GOAL (data only)" in user
    assert "ana.ruiz" not in user

    # Saved with the strategy sent back: the model is not asked again for it.
    writer.answers = [_drafts(2), _drafts(2)]
    applied = await world.intake.apply(
        TENANT,
        materials,
        by=OWNER.user_id,
        administrator=True,
        goal=GOAL,
        answers={"strategy": proposal.strategy},
    )
    assert len(writer.asked) == 3
    saved = [world.campaign_rows.rows[item] for item in applied.campaign_ids]
    by_name = {item.name: item for item in saved}
    nursing_campaign = by_name["Nursing leaders"]
    assert (nursing_campaign.content_mode, nursing_campaign.ai_written) == ("ai_write", True)
    assert nursing_campaign.hold_reason == AI_HOLD
    assert json.loads(nursing_campaign.strategy)["audience"] == "Nursing leaders"
    steps = await world.campaign_rows.steps(TENANT, nursing_campaign.id, 1)
    assert len(steps) == 2
    assert steps[1].delay == 4
    assert by_name[OTHERS].hold_reason == OTHERS_HOLD
    view = await world.campaigns.view(TENANT, nursing_campaign.id)
    assert view.launch_gaps
    assert not any(item.approved for item in view.checkpoints)
    # Nothing is sent until a person approves and launches.
    await _passes(world, 2)
    assert world.google.sent == []


async def test_a_strategy_sent_back_changed_is_refused() -> None:
    world = await _world()
    with pytest.raises(ValidationError):
        await world.intake.propose(
            TENANT,
            [Material(filename="leads.csv", data=LIST.encode())],
            goal=GOAL,
            answers={"strategy": _strategy(new_per_day=900)},
        )


async def test_an_unusable_strategy_leaves_the_list_as_one_group() -> None:
    world = await _world()
    _writer(world).answers = ["Sure! Here is my plan: email everyone."]
    proposal = await world.intake.propose(
        TENANT, [Material(filename="leads.csv", data=LIST.encode())], goal=GOAL
    )
    assert proposal.strategy == ""
    assert len(proposal.campaigns) == 1
    assert any("not usable" in item for item in proposal.warnings)


async def test_a_goal_alone_asks_only_for_the_list_and_the_answer_refines_the_plan() -> None:
    world = await _world()
    asked = await world.intake.propose(TENANT, [], goal=GOAL)
    assert [item.key for item in asked.questions] == ["contacts"]
    assert _writer(world).asked == []
    _writer(world).answers = [_strategy()]
    answered = await world.intake.propose(TENANT, [], goal=GOAL, answers={"contacts": LIST})
    assert "contacts" not in [item.key for item in answered.questions]
    assert sum(len(item.contacts) for item in answered.campaigns) == 6
    assert answered.strategy


async def test_a_client_s_own_groups_and_emails_are_never_replaced_by_a_strategy() -> None:
    world = await _world()
    await _launched(world)
    assert all("strategy" not in system.lower() for system, _ in _writer(world).asked)


# What we noticed


def test_insights_count_with_sample_sizes() -> None:
    early = insights([StepStats(1, 10, 2, 1, 1, 6)])
    assert early.notes[0].startswith("Too early to tell: 10 emails")
    assert early.suggestions == ()
    result = insights(
        [
            StepStats(step=1, sent=120, replies=6, positive=3, booking_clicks=2, opens=40),
            StepStats(step=2, sent=100, replies=8, positive=2, booking_clicks=1, opens=30),
            StepStats(step=3, sent=60, replies=0, positive=0, booking_clicks=0, opens=10),
        ]
    )
    assert (result.sent, result.replies, result.positive, result.booking_clicks) == (280, 14, 5, 3)
    assert result.reply_rate == 5.0
    assert result.steps[1].reply_rate == 8.0
    assert result.steps[0].positive_rate == 50.0
    assert "14 replies from 280 emails sent (5.0%)." in result.notes
    assert any("Email 2 brought the most replies" in note for note in result.notes)
    assert any("clicks, not meetings" in note for note in result.notes)
    assert any("only a signal" in note for note in result.notes)
    assert any("Email 3 has had no replies from 60 sent" in tip for tip in result.suggestions)
    assert MIN_SAMPLE == 30


async def test_a_campaign_report_counts_replies_positive_and_booking_clicks() -> None:
    world, dme = await _live()
    agent = await world.agents.get(TENANT)
    assert agent is not None
    booking = "https://book.example.org/pat"
    await world.agents.save(
        replace(agent, settings=replace(agent.settings, booking_url=booking)), now=world.now
    )
    world.read_with_ai = False
    sends = _first_sends(world, dme)
    for index, send in enumerate(sends[:3]):
        assert send.lead_id is not None
        world.replies.rows[uuid4()] = Reply(
            id=uuid4(),
            tenant_id=TENANT,
            lead_id=send.lead_id,
            thread_id=send.thread_id,
            message_id=f"m-{index}",
            from_address=send.to_address,
            subject="Re: x",
            snippet="ok",
            kind="interested" if index == 0 else "not_interested",
            received_at=send.created_at + timedelta(hours=2),
            created_at=send.created_at + timedelta(hours=2),
        )
    for url, scanner in (
        (booking + "/", False),
        (booking, True),
        ("https://other.example.org", False),
    ):
        world.events.rows.append(
            Event(
                id=uuid4(),
                tenant_id=TENANT,
                send_id=sends[0].id,
                lead_id=sends[0].lead_id or uuid4(),
                kind="click",
                url=url,
                likely_scanner=scanner,
                created_at=world.now,
            )
        )
    report = await world.results.report(TENANT, dme.id)
    assert (report.sent, report.replies, report.positive, report.booking_clicks) == (5, 3, 1, 1)
    assert report.steps[0].step == 1
    # The weekly summary names the campaign.
    weekly = await world.weekly.this_week(TENANT)
    assert dme.name in weekly.summary
