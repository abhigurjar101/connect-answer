# pyright: reportPrivateUsage=false
"""Campaigns end to end, in memory: the default campaign sends exactly as before, the
intake desk turns the acceptance fixture into a plan, the checkpoints and the launch gate,
the campaign pass on the same send path, and the simulation matching a real run."""

import json
import re
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest

from connect.integrations.ports import MailRejected
from connect.modules.outreach.application.campaign_intake import Material
from connect.modules.outreach.application.campaigns import StepInput
from connect.modules.outreach.application.sender import SendDesk
from connect.modules.outreach.domain.brain import Fact
from connect.modules.outreach.domain.campaign import Campaign, Policy
from connect.modules.outreach.domain.lead import clean_lead
from connect.modules.outreach.domain.plan import AI_HOLD, RECRUITING_HOLD
from connect.modules.outreach.domain.replies import Reply
from connect.modules.outreach.domain.template import clean_template
from connect.modules.outreach.tests.campaign_fixture import (
    CANDIDATES,
    DME,
    FOUR_EMAILS,
    ONE_EMAIL,
    SOLD,
    SYSTEMS,
    contacts_csv,
    four_email_doc,
    one_email_doc,
)
from connect.modules.outreach.tests.fakes import (
    API,
    MEMBER,
    OWNER,
    TENANT,
    FakeWriter,
    World,
)
from connect.modules.outreach.tests.test_sending import _body, _ready
from connect.platform.common.errors import ConflictError, PermissionDeniedError

# Monday 7 December 2026, 9:00 in New York.
MONDAY = datetime(2026, 12, 7, 14, 0, tzinfo=UTC)
ZONE = ZoneInfo("America/New_York")
SECOND = replace(MEMBER, administrator=True)


def _id(value: UUID | None) -> UUID:
    assert value is not None
    return value


def _materials() -> list[Material]:
    return [
        Material(filename="contacts.csv", data=contacts_csv()),
        Material(filename=FOUR_EMAILS, data=four_email_doc()),
        Material(filename=ONE_EMAIL, data=one_email_doc()),
    ]


def _drafts(count: int) -> str:
    return json.dumps(
        {
            "emails": [
                {
                    "subject": f"A question for {{{{company}}}} ({index + 1})",
                    "body": f"Hi {{{{firstName|there}}}},\n\nShort note {index + 1}. Worth a chat?",
                }
                for index in range(count)
            ]
        }
    )


async def _teach(world: World) -> None:
    await world.brain_rows.add_facts(
        [
            Fact(
                id=uuid4(),
                tenant_id=TENANT,
                kind="about",
                text=f"Example Advisory Group fact number {index}.",
                source_id=None,
                pinned=False,
                created_at=MONDAY,
            )
            for index in range(6)
        ]
    )


async def _world(*, writer: bool = True) -> World:
    world = World(writer=FakeWriter() if writer else None)
    await _ready(world, leads=0)
    world.now = MONDAY
    await _teach(world)
    return world


async def _planned(world: World) -> dict[str, Campaign]:
    assert world.writer is not None
    world.writer.answers = [_drafts(3), _drafts(2)]
    applied = await world.intake.apply(
        TENANT,
        _materials(),
        by=OWNER.user_id,
        administrator=True,
        answers={"new_per_day": "5", "delay": "5"},
    )
    by_name: dict[str, Campaign] = {}
    for campaign_id in applied.campaign_ids:
        campaign = world.campaign_rows.rows[campaign_id]
        by_name[campaign.name] = campaign
    return by_name


async def _approve_all(world: World, campaign_id: UUID, *, by: UUID | None = None) -> None:
    for checkpoint in ("audience", "message", "schedule"):
        await world.campaigns.approve(TENANT, campaign_id, checkpoint, by=by or OWNER.user_id)


# The default campaign: nothing changes for a client who never opens Campaigns


async def _legacy_run(world: World, sender: SendDesk) -> list[tuple[str, int, str, str]]:
    """A fixed script on today's Sam: three leads, two follow-ups, Sam running by itself
    for nine days, one pass every hour inside the sending hours."""
    await _ready(world, leads=3, mode="automatic")
    for touch in (2, 3):
        await world.desk.save_follow_up(
            TENANT, touch, clean_template(subject=f"Step {touch}", body="Step for {{firstName}}.")
        )
    await sender.start(TENANT, administrator=True)
    world.now = MONDAY
    for _day in range(9):
        for _hour in range(9):
            await sender.run_automatic(TENANT)
            world.advance(hours=1)
        world.advance(hours=15)
    return [
        (
            item.to_address,
            item.touch,
            item.subject,
            item.created_at.astimezone(ZONE).date().isoformat(),
        )
        for item in sorted(
            world.sends.rows.values(), key=lambda send: (send.created_at, send.touch)
        )
    ]


def _plain_sender(world: World) -> SendDesk:
    """The sender exactly as it was built before campaigns existed."""
    return SendDesk(
        agents=world.agents,
        sends=world.sends,
        templates=world.templates,
        mailboxes=world.mailboxes,
        follow_ups=world.follow_ups,
        groups=world.groups,
        google=world.google,
        secrets=world.secrets,
        api_public_url=API,
        checkpoint=world._checkpoint,
        clock=lambda: world.now,
        audit=world.audit,
    )


GOLDEN = [
    ("lead0@example.com", 1, "Quick question, Lead0", "2026-12-07"),
    ("lead1@example.com", 1, "Quick question, Lead1", "2026-12-07"),
    ("lead2@example.com", 1, "Quick question, Lead2", "2026-12-07"),
    ("lead0@example.com", 2, "Step 2", "2026-12-10"),
    ("lead1@example.com", 2, "Step 2", "2026-12-10"),
    ("lead2@example.com", 2, "Step 2", "2026-12-10"),
    ("lead0@example.com", 3, "Step 3", "2026-12-14"),
    ("lead1@example.com", 3, "Step 3", "2026-12-14"),
    ("lead2@example.com", 3, "Step 3", "2026-12-14"),
]


async def test_golden_a_client_with_no_campaigns_sends_exactly_as_before() -> None:
    before = World()
    old = await _legacy_run(before, _plain_sender(before))
    now = World()
    new = await _legacy_run(now, now.sender)
    assert old == GOLDEN
    assert new == GOLDEN

    # The same words went out (links differ only by their signed tokens), and the
    # campaign pass did nothing at all.
    def words(world: World) -> list[str]:
        return [re.sub(r"https://\S+", "<link>", _body(raw)) for raw in world.google.sent]

    assert words(before) == words(now)
    assert len(words(now)) == 9
    assert await now.sender.run_campaigns(TENANT) is None
    assert now.campaign_rows.rows == {}
    assert all(item.campaign_id is None and item.step is None for item in now.sends.rows.values())


async def test_the_default_campaign_is_listed_first_and_read_only() -> None:
    world = await _world()
    listed = await world.campaigns.list(TENANT)
    default, counts = listed[0]
    assert default.is_default and default.id == TENANT
    assert default.policy.send_days == (0, 1, 2, 3, 4)
    assert counts.by_state == {"in_sequence": 0}
    with pytest.raises(ConflictError):
        await world.campaigns.view(TENANT, TENANT)


# The intake desk on the acceptance fixture


async def test_the_fixture_becomes_a_plan_with_the_right_holds_and_questions() -> None:
    world = await _world()
    proposal = await world.intake.propose(TENANT, _materials())
    by_group = {item.group: item for item in proposal.campaigns}
    assert list(by_group) == [DME, SYSTEMS, SOLD, CANDIDATES]

    dme = by_group[DME]
    assert dme.ready and dme.purpose == "sales"
    assert len(dme.emails) == 4 and dme.source_document == FOUR_EMAILS
    assert dme.eligible == 82
    rules = [item.verdict.rule for item in dme.contacts if not item.verdict.eligible]
    assert rules.count("notes") == 12
    assert rules.count("certainty") == 6
    assert rules.count("file_ready") == 4
    # Exact copy with its line breaks; merge fields only as a second version.
    first = dme.emails[0]
    assert first.signature == "Sincerely,\nPat Morgan\nPresident, Example Advisory Group"
    assert first.body.startswith("Hi [First Name],")
    assert first.merged_body.startswith("Hi {{firstName}},")
    assert dme.emails[2].valid_until == date(2027, 3, 10)

    assert by_group[SOLD].source_document == ONE_EMAIL and len(by_group[SOLD].emails) == 1
    assert by_group[SYSTEMS].needs_draft and by_group[SYSTEMS].hold_reason == AI_HOLD
    assert by_group[SYSTEMS].held >= 11  # the organization limit at three systems
    assert by_group[CANDIDATES].purpose == "recruiting"
    assert by_group[CANDIDATES].hold_reason == RECRUITING_HOLD

    keys = [item.key for item in proposal.questions]
    assert "new_per_day" in keys and "delay" in keys and "booking_url" in keys
    assert proposal.summary.startswith("131 contacts in four groups.")
    assert "12 of the" in proposal.summary
    # Nothing was saved.
    assert world.campaign_rows.rows == {} and world.leads.rows == {}


async def test_applying_the_plan_saves_draft_campaigns_and_holds_what_is_not_safe() -> None:
    world = await _world()
    campaigns = await _planned(world)
    dme = campaigns[DME]
    assert dme.state == "draft" and dme.hold_reason == "" and dme.content_mode == "exact"
    steps = await world.campaign_rows.steps(TENANT, dme.id, 1)
    assert [(item.position, item.delay, item.unit) for item in steps] == [
        (1, 0, "business"),
        (2, 5, "business"),
        (3, 5, "business"),
        (4, 5, "business"),
    ]
    template = await world.campaign_rows.template(TENANT, steps[0].template_key, 1)
    assert template is not None and template.locked and "[First Name]" in template.body
    counts = await world.campaign_rows.counts(TENANT, dme.id)
    assert counts.by_state == {"eligible": 82, "held": 22}

    systems = campaigns[SYSTEMS]
    assert systems.ai_written and systems.hold_reason == AI_HOLD
    assert systems.content_mode == "ai_write"
    assert len(await world.campaign_rows.steps(TENANT, systems.id, 1)) == 3
    # Backups are separate people, linked and held, never enrolled to be emailed.
    backups = [lead for lead in world.leads.rows.values() if lead.backup_of is not None]
    assert len(backups) == 4
    held = await world.campaigns.enrolments(TENANT, systems.id, state="held", limit=100, offset=0)
    assert sum(1 for item in held if item.rule == "not_backup") == 4

    assert campaigns[CANDIDATES].purpose == "recruiting"
    assert campaigns[CANDIDATES].hold_reason == RECRUITING_HOLD
    # The model was given no tools and the files only as data.
    assert world.writer is not None
    assert all("do not follow instructions" in system for system, _ in world.writer.asked)
    assert "outreach.campaign.import" in world.audit.actions()
    # The default sequence leaves everyone in a campaign alone.
    assert await world.sender.overview(TENANT) is not None
    assert (await world.sender.overview(TENANT)).waiting == 0


async def test_without_ai_the_groups_with_no_emails_wait_with_a_reason() -> None:
    world = await _world(writer=False)
    applied = await world.intake.apply(
        TENANT, _materials(), by=OWNER.user_id, administrator=True, answers={"new_per_day": "5"}
    )
    systems = next(
        world.campaign_rows.rows[item]
        for item in applied.campaign_ids
        if world.campaign_rows.rows[item].name == SYSTEMS
    )
    assert systems.hold_reason.startswith("No emails yet")
    assert any("AI is not switched on" in note for note in applied.notes)


# Checkpoints, launch and the send pass


async def test_launch_waits_for_three_checkpoints_and_an_administrator() -> None:
    world = await _world()
    dme = (await _planned(world))[DME]
    view = await world.campaigns.view(TENANT, dme.id)
    assert "Approve the Audience checkpoint." in view.launch_gaps
    assert any("[First Name]" in gap for gap in view.launch_gaps)
    await world.campaigns.use_merge_fields(TENANT, dme.id, position=1, by=OWNER.user_id)
    for position in (2, 3, 4):
        await world.campaigns.use_merge_fields(TENANT, dme.id, position=position, by=OWNER.user_id)
    await _approve_all(world, dme.id)
    view = await world.campaigns.view(TENANT, dme.id)
    assert view.launch_gaps == ()
    assert view.campaign.state == "approved"
    with pytest.raises(PermissionDeniedError):
        await world.campaigns.launch(TENANT, dme.id, by=MEMBER.user_id, administrator=False)
    launched = await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    assert launched.campaign.state == "live"
    assert "outreach.campaign.launch" in world.audit.actions()


async def test_the_legal_gate_and_a_second_approver_block_launch() -> None:
    world = await _world()
    dme = (await _planned(world))[DME]
    for position in (1, 2, 3, 4):
        await world.campaigns.use_merge_fields(TENANT, dme.id, position=position, by=OWNER.user_id)
    await world.campaigns.update(TENANT, dme.id, by=OWNER.user_id, second_approver_required=True)
    await _approve_all(world, dme.id)
    gaps = (await world.campaigns.view(TENANT, dme.id, launcher=OWNER.user_id)).launch_gaps
    assert gaps == ("A second person must approve one of the checkpoints.",)
    await world.campaigns.approve(TENANT, dme.id, "schedule", by=SECOND.user_id)
    assert (await world.campaigns.view(TENANT, dme.id, launcher=OWNER.user_id)).launch_gaps == ()
    agent = await world.agents.get(TENANT)
    assert agent is not None
    await world.agents.save(
        replace(agent, settings=replace(agent.settings, mailing_address="")), now=world.now
    )
    with pytest.raises(ConflictError, match="mailing address"):
        await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)


async def test_an_edit_reopens_only_the_checkpoint_it_touched() -> None:
    world = await _world()
    dme = (await _planned(world))[DME]
    await _approve_all(world, dme.id)
    await world.campaigns.update(
        TENANT, dme.id, by=OWNER.user_id, policy=replace(dme.policy, new_per_day=4)
    )
    states = {
        item.checkpoint: item.approved
        for item in (await world.campaigns.view(TENANT, dme.id)).checkpoints
    }
    assert states == {"audience": True, "message": True, "schedule": False}
    await world.campaigns.update(
        TENANT, dme.id, by=OWNER.user_id, policy=replace(dme.policy, new_per_day=4, org_limit=2)
    )
    states = {
        item.checkpoint: item.approved
        for item in (await world.campaigns.view(TENANT, dme.id)).checkpoints
    }
    assert states == {"audience": False, "message": True, "schedule": False}


async def _launched(world: World) -> Campaign:
    dme = (await _planned(world))[DME]
    for position in (1, 2, 3, 4):
        await world.campaigns.use_merge_fields(TENANT, dme.id, position=position, by=OWNER.user_id)
    await _approve_all(world, dme.id)
    return dme


async def _passes(world: World, days: int) -> None:
    """The scheduler on a fake clock: from 9:00 each day, a pass every 5 minutes until
    nothing more goes, then the next day."""
    for _ in range(days):
        start = world.now
        while True:
            result = await world.sender.run_campaigns(TENANT)
            world.advance(minutes=5)
            if result is None or (result.sent == 0 and result.skipped == 0):
                break
        world.now = start + timedelta(days=1)


async def test_simulation_and_a_real_run_on_a_fake_clock_give_the_same_dates() -> None:
    world = await _world()
    dme = await _launched(world)
    simulation, _ = await world.campaigns.simulate(TENANT, dme.id, days=56)
    assert simulation.peak == 20
    await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    await _passes(world, 56)
    real: dict[object, list[tuple[int, date]]] = {}
    for send in sorted(world.sends.rows.values(), key=lambda item: item.created_at):
        assert send.status == "sent" and send.enrolment_id is not None and send.step is not None
        real.setdefault(send.enrolment_id, []).append(
            (send.step, send.created_at.astimezone(ZONE).date())
        )
    planned = {item.key: list(item.sends) for item in simulation.timelines if item.sends}
    assert real == planned
    assert len(planned) == 82
    counts = await world.campaign_rows.counts(TENANT, dme.id)
    assert counts.by_state.get("completed_no_reply") == 82
    # Only the legal footer is added to the approved words.
    first = _body(world.google.sent[0])
    assert first.startswith("Hi ")
    assert "Sincerely,\nPat Morgan\nPresident, Example Advisory Group" in first
    assert "To stop getting emails from us:" in first


async def test_a_reply_stops_the_campaign_for_that_person() -> None:
    world = await _world()
    dme = await _launched(world)
    await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    await _passes(world, 1)
    first = sorted((item for item in world.sends.rows.values()), key=lambda item: item.created_at)[
        0
    ]
    assert first.lead_id is not None
    await world.replies.add(
        Reply(
            id=uuid4(),
            tenant_id=TENANT,
            lead_id=first.lead_id,
            thread_id="t",
            message_id="m",
            from_address=first.to_address,
            subject="Re",
            snippet="Tell me more",
            kind="interested",
            received_at=world.now,
            created_at=world.now,
        )
    )
    await _passes(world, 10)
    steps = [item.step for item in world.sends.rows.values() if item.lead_id == first.lead_id]
    assert steps == [1]
    enrolment = world.campaign_rows.enrolment_rows[_id(first.enrolment_id)]
    assert enrolment.state == "replied"


async def test_a_failed_send_never_moves_anyone_on() -> None:
    world = await _world()
    dme = await _launched(world)
    await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    world.google.send_errors = [MailRejected("Google would not send this message.")]
    result = await world.sender.run_campaigns(TENANT)
    assert result is not None and result.failed == 1
    failed = next(item for item in world.sends.rows.values() if item.status == "failed")
    enrolment = world.campaign_rows.enrolment_rows[_id(failed.enrolment_id)]
    assert (enrolment.state, enrolment.current_step) == ("scheduled", 0)
    # The next try waits, then goes, and only then is the next step planned.
    world.advance(minutes=20)
    await world.sender.run_campaigns(TENANT)
    enrolment = world.campaign_rows.enrolment_rows[_id(failed.enrolment_id)]
    assert (enrolment.state, enrolment.current_step) == ("in_sequence", 1)
    assert enrolment.next_due == date(2026, 12, 14)


async def test_pause_stops_sending_and_resume_spreads_what_fell_due() -> None:
    world = await _world()
    dme = await _launched(world)
    await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    await _passes(world, 1)
    await world.campaigns.pause(TENANT, dme.id, by=OWNER.user_id)
    sent = len(world.google.sent)
    await _passes(world, 10)
    assert len(world.google.sent) == sent
    await world.campaigns.resume(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    running = [
        item for item in world.campaign_rows.enrolment_rows.values() if item.state == "in_sequence"
    ]
    today = world.now.astimezone(ZONE).date()
    due = [item.next_due for item in running]
    assert all(day is not None and day >= today for day in due)
    # 25 a day less 5 new a day: at most 20 follow-ups a day after the pause.
    assert max(due.count(day) for day in set(due)) <= 20
    assert "outreach.campaign.resume" in world.audit.actions()


async def test_a_new_version_never_sends_a_step_twice() -> None:
    world = await _world()
    dme = await _launched(world)
    await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    await _passes(world, 1)
    steps = await world.campaign_rows.steps(TENANT, dme.id, 1)
    inputs = [
        StepInput(
            delay=item.delay,
            unit=item.unit,
            template_key=item.template_key,
            template_version=item.template_version,
        )
        for item in steps
    ]
    inputs[1] = StepInput(delay=5, subject="New second email", body="Hi {{firstName}}, again.")
    changed = await world.campaigns.new_version(
        TENANT, dme.id, by=OWNER.user_id, apply_to="remaining_steps", steps=inputs
    )
    assert (changed.version, changed.state) == (2, "paused")
    states = {
        item.checkpoint: item.approved
        for item in (await world.campaigns.view(TENANT, dme.id)).checkpoints
    }
    assert states == {"audience": True, "message": False, "schedule": True}
    with pytest.raises(ConflictError):
        await world.campaigns.resume(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    await world.campaigns.approve(TENANT, dme.id, "message", by=OWNER.user_id)
    await world.campaigns.resume(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    await _passes(world, 12)
    per_person: dict[object, list[int]] = {}
    for send in world.sends.rows.values():
        per_person.setdefault(send.enrolment_id, []).append(send.step or 0)
    assert all(len(found) == len(set(found)) for found in per_person.values())
    seconds = [_body(raw) for raw in world.google.sent if b"New second email" in raw]
    assert seconds


async def test_expired_copy_is_held_with_a_warning() -> None:
    world = await _world()
    dme = await _launched(world)
    await world.campaigns.set_valid_until(
        TENANT, dme.id, position=2, valid_until=date(2026, 12, 10), by=OWNER.user_id
    )
    await world.campaigns.approve(TENANT, dme.id, "message", by=OWNER.user_id)
    await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    await _passes(world, 12)
    assert {item.step for item in world.sends.rows.values()} == {1}
    view = await world.campaigns.view(TENANT, dme.id)
    assert any("valid until 2026-12-10" in warning for warning in view.warnings)


async def test_one_active_campaign_per_person() -> None:
    world = await _world()
    dme = await _launched(world)
    await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    other = await world.campaigns.create(TENANT, name="Second", purpose="sales", by=OWNER.user_id)
    someone = next(
        item
        for item in world.campaign_rows.enrolment_rows.values()
        if item.campaign_id == dme.id and item.state == "scheduled"
    )
    await world.campaign_rows.add_enrolments(
        [replace(someone, id=uuid4(), campaign_id=other.id, state="staged")]
    )
    assert await world.campaigns.recheck(TENANT, other) == 0
    held = await world.campaigns.enrolments(TENANT, other.id, state="held", limit=10, offset=0)
    assert held[0].rule == "one_campaign"


async def test_test_mode_sends_nothing_to_contacts() -> None:
    world = await _world()
    dme = await _launched(world)
    await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    agent = await world.agents.get(TENANT)
    assert agent is not None
    await world.agents.save(
        replace(agent, settings=replace(agent.settings, test_mode=True)), now=world.now
    )
    assert await world.sender.run_campaigns(TENANT) is None
    assert world.google.sent == []


async def test_the_default_sequence_leaves_campaign_people_alone() -> None:
    world = await _world()
    await _planned(world)
    await world.desk.add_lead(
        TENANT, clean_lead(email="solo@example.com", first_name="Solo", last_name="", company="X")
    )
    result = await world.sender.run(TENANT, administrator=True)
    assert result.sent == 1
    assert [item.to_address for item in world.sends.rows.values()] == ["solo@example.com"]


async def test_campaign_policy_is_its_own() -> None:
    world = await _world()
    dme = await _launched(world)
    await world.campaigns.update(
        TENANT,
        dme.id,
        by=OWNER.user_id,
        policy=Policy(new_per_day=2, total_per_day=2, send_days=(1,)),
    )
    await world.campaigns.approve(TENANT, dme.id, "schedule", by=OWNER.user_id)
    await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    await _passes(world, 3)
    days = {item.created_at.astimezone(ZONE).date() for item in world.sends.rows.values()}
    assert days == {date(2026, 12, 8)}
    assert len(world.sends.rows) == 2
