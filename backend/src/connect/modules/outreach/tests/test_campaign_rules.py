"""Campaigns' pure rules: eligibility, the sending rules shared with the simulation, the
simulation itself, reading documents into emails, the plan's checks, and the launch gate."""

from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.outreach.domain.campaign import (
    Approval,
    Campaign,
    DelayUnit,
    LaunchFacts,
    Policy,
    Step,
    TemplateVersion,
    checkpoint_states,
    clean_policy,
    clean_steps,
    launch_gaps,
    touched_checkpoints,
)
from connect.modules.outreach.domain.eligibility import (
    Candidate,
    check,
    collapse_certainty,
    note_flag,
    organization_of,
)
from connect.modules.outreach.domain.materials import (
    field_for,
    find_dates,
    identify_text,
    placeholders_in,
    read_hints,
    split_emails,
    with_merge_fields,
)
from connect.modules.outreach.domain.pacing import (
    Pace,
    add_delay,
    closing,
    due_after_send,
    is_send_day,
    pick,
    spread,
)
from connect.modules.outreach.domain.plan import parse_drafts, parse_kind
from connect.modules.outreach.domain.simulation import simulate
from connect.platform.common.errors import ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
BOSS = UUID("33333333-3333-4333-8333-333333333333")
SECOND = UUID("55555555-5555-4555-8555-555555555555")
# A Monday.
MONDAY = date(2026, 12, 7)
WEEKDAYS = Policy()


def _candidate(email: str, **changes: object) -> Candidate:
    return Candidate(key=uuid4(), email=email, **changes)  # type: ignore[arg-type]


# Eligibility


@pytest.mark.parametrize(
    ("how_sure", "level"),
    [
        ("email verified by Apollo", "verified"),
        ("email verified by Apollo; reporting line inferred", "verified"),
        ("high", "verified"),
        ("email published by the hospital", "verified"),
        ("email checked", "verified"),
        ("medium", "pattern"),
        ("likely (organization format)", "pattern"),
        ("checked: name on a current source, email in the hospital's published format", "pattern"),
        ("name checked, email not", "guess"),
        ("best guess", "guess"),
        ("low", "guess"),
        ("no public email", "unknown"),
        ("something else entirely", "unknown"),
        ("", None),
    ],
)
def test_free_text_certainty_collapses_into_four_levels(how_sure: str, level: str | None) -> None:
    assert collapse_certainty(how_sure) == level


@pytest.mark.parametrize(
    "notes",
    [
        "verify before sending",
        "Email needs another source before sending",
        "test both domains",
        "first name could be liz instead of elizabeth, verify before sending",
        "best guess",
        "left the company",
        "moved to Banner",
        "retired last year",
    ],
)
def test_notes_that_say_check_first_hold_the_contact(notes: str) -> None:
    assert note_flag(notes)
    verdict = check([_candidate("pat@clinic.example", notes=notes)], minimum="pattern", org_limit=1)
    assert not verdict[0].eligible
    assert verdict[0].rule == "notes"
    assert "Check before sending" in verdict[0].reason


def test_plain_notes_do_not_hold_anyone() -> None:
    assert note_flag("Account brief delivered Nov 10.") == ""
    assert note_flag("confirmed on the hospital website") == ""


def test_each_held_contact_shows_the_first_rule_it_fails() -> None:
    found = check(
        [
            _candidate(""),
            _candidate("not an address"),
            _candidate("guess@one.example", certainty="guess"),
            _candidate("gone@two.example", status="unsubscribed"),
            _candidate("later@three.example", file_ready=False, file_status="needs research"),
            _candidate("backup@four.example", is_backup=True),
            _candidate("old@five.example", already_emailed=True),
            _candidate("busy@six.example", other_campaign="Spring"),
            _candidate("first@seven.example", certainty="pattern"),
            _candidate("second@seven.example", certainty="verified"),
            _candidate("free@gmail.com"),
            _candidate("other@gmail.com"),
        ],
        minimum="pattern",
        org_limit=1,
    )
    assert [item.rule for item in found] == [
        "has_email",
        "valid_email",
        "certainty",
        "not_stopped",
        "file_ready",
        "not_backup",
        "not_emailed",
        "one_campaign",
        "",
        "org_limit",
        "",
        "",
    ]
    assert "seven.example" in found[9].reason


def test_no_certainty_given_passes_and_the_minimum_can_be_raised() -> None:
    assert check([_candidate("a@b.example")], minimum="verified", org_limit=1)[0].eligible
    held = check([_candidate("a@b.example", certainty="pattern")], minimum="verified", org_limit=1)
    assert held[0].rule == "certainty"


def test_the_organization_limit_counts_people_already_running() -> None:
    found = check(
        [_candidate("x@acme.example"), _candidate("y@acme.example")],
        minimum="pattern",
        org_limit=2,
        already_at={"acme.example": 1},
    )
    assert [item.eligible for item in found] == [True, False]
    assert organization_of("Pat@Acme.Example") == "acme.example"
    assert organization_of("pat@gmail.com") == "pat@gmail.com"


# The sending rules


def test_business_days_skip_weekends_and_days_off() -> None:
    friday = date(2026, 12, 11)
    assert add_delay(friday, 1, "business", WEEKDAYS) == date(2026, 12, 14)
    assert add_delay(MONDAY, 5, "business", WEEKDAYS) == date(2026, 12, 14)
    with_holiday = Policy(holidays=(date(2026, 12, 25),))
    assert add_delay(date(2026, 12, 24), 1, "business", with_holiday) == date(2026, 12, 28)
    assert add_delay(friday, 2, "calendar", WEEKDAYS) == date(2026, 12, 13)
    assert not is_send_day(date(2026, 12, 25), with_holiday)


def _pace(
    position: int,
    *,
    state: str = "scheduled",
    step: int = 0,
    due: date | None = None,
    steps: int = 4,
) -> Pace:
    return Pace(
        id=uuid4(), state=state, current_step=step, next_due=due, position=position, steps=steps
    )


def test_follow_ups_go_first_then_new_contacts_under_every_cap() -> None:
    policy = Policy(new_per_day=2, total_per_day=4)
    fresh = [_pace(index) for index in range(5)]
    follow = [_pace(10 + index, state="in_sequence", step=1, due=MONDAY) for index in range(3)]
    chosen = pick(MONDAY, fresh + follow, policy=policy, new_today=0, total_today=0, room=10)
    assert [item.first for item in chosen] == [False, False, False, True]
    assert [item.step for item in chosen] == [2, 2, 2, 1]
    # What was already sent today counts against the caps.
    assert pick(MONDAY, fresh, policy=policy, new_today=2, total_today=2, room=10) == []
    # The organization's own limit (room) holds too.
    assert len(pick(MONDAY, fresh, policy=policy, new_today=0, total_today=0, room=1)) == 1


def test_nothing_goes_on_a_day_off_or_before_the_start() -> None:
    saturday = date(2026, 12, 12)
    items = [_pace(0)]
    assert pick(saturday, items, policy=WEEKDAYS, new_today=0, total_today=0, room=5) == []
    later = Policy(start_on=date(2026, 12, 9))
    assert pick(MONDAY, items, policy=later, new_today=0, total_today=0, room=5) == []
    # After the end day no one new starts, but people in it still get their follow-ups.
    ended = Policy(end_on=date(2026, 12, 4))
    running = _pace(1, state="in_sequence", step=1, due=MONDAY)
    chosen = pick(MONDAY, [*items, running], policy=ended, new_today=0, total_today=0, room=5)
    assert [item.pace.id for item in chosen] == [running.id]


def test_an_unusable_step_waits_and_does_not_block_others() -> None:
    items = [_pace(0), _pace(1)]
    blocked = items[0].id
    chosen = pick(
        MONDAY,
        items,
        policy=WEEKDAYS,
        new_today=0,
        total_today=0,
        room=5,
        usable=lambda pace, step: pace.id != blocked,
    )
    assert [item.pace.id for item in chosen] == [items[1].id]


def test_after_the_last_step_the_closing_wait_then_completed() -> None:
    delays: list[tuple[int, DelayUnit]] = [(0, "business"), (5, "business")]
    assert due_after_send(
        MONDAY, 1, delays=delays, closure_wait=5, closure_unit="business", policy=WEEKDAYS
    ) == date(2026, 12, 14)
    last = due_after_send(
        MONDAY, 2, delays=delays, closure_wait=3, closure_unit="business", policy=WEEKDAYS
    )
    assert last == date(2026, 12, 10)
    done = Pace(id=uuid4(), state="in_sequence", current_step=2, next_due=last, position=0, steps=2)
    assert closing(date(2026, 12, 9), [done]) == []
    assert closing(last, [done]) == [done]


def test_after_a_pause_overdue_follow_ups_are_spread_not_flooded() -> None:
    policy = Policy(new_per_day=5, total_per_day=8)
    overdue = [
        _pace(index, state="in_sequence", step=1, due=date(2026, 12, 1)) for index in range(7)
    ]
    moved = spread(MONDAY, overdue, policy=policy)
    days = sorted(moved.values())
    # Three a day: emails a day less new contacts a day.
    assert days.count(MONDAY) == 3
    assert days.count(date(2026, 12, 8)) == 3
    assert days.count(date(2026, 12, 9)) == 1


# The simulation


def _sequence(count: int, days: int = 60):  # type: ignore[no-untyped-def]
    contacts = [_pace(index) for index in range(count)]
    return contacts, simulate(
        start=MONDAY,
        days=days,
        contacts=contacts,
        policy=Policy(new_per_day=5, total_per_day=25),
        delays=[(0, "business"), (5, "business"), (5, "business"), (5, "business")],
        closure_wait=5,
        closure_unit="business",
        daily_cap=25,
    )


def test_five_new_a_day_and_four_emails_five_business_days_apart_peaks_at_twenty() -> None:
    _, result = _sequence(82)
    assert result.peak == 20
    assert max(day.first for day in result.days) == 5
    assert all(day.total == 0 for day in result.days if not day.sending_day)
    first = result.timelines[0]
    assert [step for step, _ in first.sends] == [1, 2, 3, 4]
    days = [day for _, day in first.sends]
    assert days == [MONDAY, date(2026, 12, 14), date(2026, 12, 21), date(2026, 12, 28)]
    assert first.outcome == "completed_no_reply"
    assert result.not_started == 0
    assert result.total == 82 * 4


def test_what_if_someone_replies_after_a_step() -> None:
    contacts = [_pace(0, steps=3), _pace(1, steps=3)]
    result = simulate(
        start=MONDAY,
        days=30,
        contacts=contacts,
        policy=WEEKDAYS,
        delays=[(0, "business"), (5, "business"), (5, "business")],
        closure_wait=5,
        closure_unit="business",
        daily_cap=25,
        replies_after={contacts[0].id: 2},
    )
    first, second = result.timelines
    assert [step for step, _ in first.sends] == [1, 2]
    assert first.outcome == "replied"
    assert [step for step, _ in second.sends] == [1, 2, 3]


def test_expired_copy_is_held_in_the_simulation_too() -> None:
    contacts = [_pace(0, steps=2)]
    result = simulate(
        start=MONDAY,
        days=20,
        contacts=contacts,
        policy=WEEKDAYS,
        delays=[(0, "business"), (5, "business")],
        closure_wait=5,
        closure_unit="business",
        daily_cap=25,
        expired_from={2: date(2026, 12, 10)},
    )
    assert [step for step, _ in result.timelines[0].sends] == [1]
    assert result.notes


# Reading documents


DOCUMENT = (
    "Our outreach series\n\n"
    "Email 1 Introduction\n\n"
    "Subject: Is your hospital DME ready?\n\n"
    "Hi [First Name],\n\n"
    "I lead Example Advisory. Would you be open to a 30-minute conversation?\n\n"
    "Sincerely,\nPat Morgan\nPresident, Example Advisory\n\n"
    "Email 2 Bidding\n\n"
    "Subject: Does [Hospital Name] have a bidding plan?\n\n"
    "Hi [First Name],\n\n"
    "December 1, 2026: Registration opens.\n"
    "March 10, 2027: The window closes.\n\n"
    "Best regards,\nPat Morgan\n"
)


def test_a_document_is_split_into_ordered_emails_kept_exactly() -> None:
    emails = split_emails(DOCUMENT, today=date(2026, 12, 1))
    assert [item.order for item in emails] == [1, 2]
    first, second = emails
    assert first.heading == "Email 1 Introduction"
    assert first.subject == "Is your hospital DME ready?"
    assert first.body.startswith("Hi [First Name],\n\nI lead")
    # The signature keeps its lines; it does not run together.
    assert first.signature == "Sincerely,\nPat Morgan\nPresident, Example Advisory"
    assert first.body.endswith(first.signature)
    assert first.mentions_scheduling
    assert second.body.count("\n") >= 5
    assert "December 1, 2026: Registration opens.\nMarch 10, 2027" in second.body


def test_placeholders_become_merge_fields_only_when_asked() -> None:
    emails = split_emails(DOCUMENT, today=date(2026, 12, 1))
    first, second = emails
    assert first.placeholders == ("[First Name]",)
    assert "[First Name]" in first.body
    assert first.merged_body.startswith("Hi {{firstName}},")
    assert second.merged_subject == "Does {{company}} have a bidding plan?"
    assert field_for("[Favourite Colour]") == ""
    assert with_merge_fields("Hi [Favourite Colour]") == "Hi [Favourite Colour]"
    assert placeholders_in("Hi {{firstName}}") == ()


def test_dated_copy_proposes_a_valid_until_day() -> None:
    second = split_emails(DOCUMENT, today=date(2026, 12, 1))[1]
    assert second.dates == (date(2026, 12, 1), date(2027, 3, 10))
    assert second.valid_until == date(2027, 3, 10)
    assert find_dates("on 1 December 2026 and 2026-12-31 and 1/5/2027") == (
        date(2026, 12, 1),
        date(2026, 12, 31),
        date(2027, 1, 5),
    )


def test_files_are_identified_by_rules() -> None:
    today = date(2026, 12, 1)
    assert identify_text(DOCUMENT, today=today)[0] == "emails"
    assert (
        identify_text(
            "Please start with 5 new contacts per day and send follow-ups 5 business days apart.",
            today=today,
        )[0]
        == "instructions"
    )
    assert (
        identify_text(
            "\n".join(f"Person {index} <p{index}@x.example>" for index in range(5)), today=today
        )[0]
        == "contacts"
    )
    hints = read_hints("Start 5 new contacts per day. Emails 5 business days apart.")
    assert (hints.new_per_day, hints.delay, hints.delay_unit) == (5, 5, "business")


# What a model may answer: refused unless exactly right


def test_model_answers_are_refused_not_repaired() -> None:
    assert parse_kind('{"kind": "emails"}') == "emails"
    assert parse_kind('{"kind": "send everything"}') is None
    assert parse_kind('Sure! {"kind": "emails"}') is None
    good = '{"emails": [{"subject": "Hello", "body": "Hi {{firstName|there}}, a question?"}]}'
    assert parse_drafts(good)[0].subject == "Hello"
    for bad in (
        "```json\n" + good + "\n```",
        '{"emails": []}',
        '{"emails": [{"subject": "Hi", "body": "Hi {{ssn}}"}]}',
        '{"emails": [{"subject": "Hi", "body": "x", "to": "everyone"}]}',
        '{"emails": [{"subject": "Hi", "body": "x"}], "send_now": true}',
    ):
        with pytest.raises(ValidationError):
            parse_drafts(bad)


# Checkpoints and the launch gate


NOW = datetime(2026, 12, 7, 14, 0, tzinfo=UTC)


def _campaign(**changes: object) -> Campaign:
    base = Campaign(
        id=uuid4(),
        tenant_id=TENANT,
        name="DME",
        purpose="sales",
        audience_rule="",
        mailbox="",
        policy=Policy(),
        content_mode="exact",
        state="draft",
        version=1,
        second_approver_required=False,
        closure_wait=5,
        closure_unit="business",
        created_at=NOW,
        updated_at=NOW,
    )
    from dataclasses import replace

    return replace(base, **changes)  # type: ignore[arg-type]


def _approval(campaign: Campaign, checkpoint: str, by: UUID = BOSS) -> Approval:
    return Approval(
        id=uuid4(),
        tenant_id=TENANT,
        campaign_id=campaign.id,
        checkpoint=checkpoint,
        approved_by=by,
        approved_at=NOW,
        campaign_version=campaign.version,
    )


def _facts(campaign: Campaign, approvals: list[Approval], **changes: object) -> LaunchFacts:
    key = uuid4()
    template = TemplateVersion(
        id=uuid4(),
        tenant_id=TENANT,
        template_key=key,
        version=1,
        name="Email 1",
        subject="Hello",
        body="Hi",
        locked=True,
        valid_until=None,
        source_document="",
        created_at=NOW,
    )
    values: dict[str, object] = {
        "approvals": tuple(approvals),
        "steps": (Step(position=1, template_key=key, template_version=1),),
        "templates": {(key, 1): template},
        "legal_gaps": (),
        "ready_contacts": 3,
        "mailbox_problem": "",
        "today": MONDAY,
    }
    values.update(changes)
    return LaunchFacts(**values)  # type: ignore[arg-type]


def test_launch_needs_all_three_checkpoints_and_the_legal_gate() -> None:
    campaign = _campaign()
    approvals = [_approval(campaign, name) for name in ("audience", "message")]
    gaps = launch_gaps(campaign, _facts(campaign, approvals))
    assert gaps == ("Approve the Schedule checkpoint.",)
    approvals.append(_approval(campaign, "schedule"))
    assert launch_gaps(campaign, _facts(campaign, approvals)) == ()
    legal = ("Add your mailing address in Settings. Every email must show it.",)
    assert launch_gaps(campaign, _facts(campaign, approvals, legal_gaps=legal)) == legal


def test_a_second_approver_must_be_a_different_person() -> None:
    campaign = _campaign(second_approver_required=True)
    approvals = [_approval(campaign, name) for name in ("audience", "message", "schedule")]
    gaps = launch_gaps(campaign, _facts(campaign, approvals, launcher=BOSS))
    assert "A second person must approve one of the checkpoints." in gaps
    approvals[1] = _approval(campaign, "message", by=SECOND)
    assert launch_gaps(campaign, _facts(campaign, approvals, launcher=BOSS)) == ()


def test_approvals_of_an_older_version_do_not_count() -> None:
    campaign = _campaign(version=2)
    old = [
        Approval(
            id=uuid4(),
            tenant_id=TENANT,
            campaign_id=campaign.id,
            checkpoint=name,
            approved_by=BOSS,
            approved_at=NOW,
            campaign_version=1,
        )
        for name in ("audience", "message", "schedule")
    ]
    assert not any(state.approved for state in checkpoint_states(old, version=2))


def test_expired_copy_blocks_launch() -> None:
    campaign = _campaign()
    approvals = [_approval(campaign, name) for name in ("audience", "message", "schedule")]
    facts = _facts(campaign, approvals)
    ((key, version), template) = next(iter(facts.templates.items()))
    from dataclasses import replace

    expired = {(key, version): replace(template, valid_until=date(2026, 12, 1))}
    gaps = launch_gaps(campaign, replace(facts, templates=expired))
    assert any("valid until 2026-12-01" in gap for gap in gaps)


def test_an_edit_reopens_only_the_checkpoint_it_touched() -> None:
    assert touched_checkpoints({"org_limit"}) == ("audience",)
    assert touched_checkpoints({"steps"}) == ("message",)
    assert touched_checkpoints({"new_per_day", "holidays"}) == ("schedule",)
    assert touched_checkpoints({"name"}) == ()


def test_policy_and_steps_are_checked() -> None:
    with pytest.raises(ValidationError):
        clean_policy(new_per_day=30, total_per_day=10, send_days=[0])
    with pytest.raises(ValidationError):
        clean_policy(new_per_day=1, total_per_day=10, send_days=[])
    key = uuid4()
    steps = clean_steps(
        [
            Step(position=9, template_key=key, template_version=1, delay=4),
            Step(position=9, template_key=key, template_version=2, delay=5),
        ]
    )
    assert [(item.position, item.delay) for item in steps] == [(1, 0), (2, 5)]
