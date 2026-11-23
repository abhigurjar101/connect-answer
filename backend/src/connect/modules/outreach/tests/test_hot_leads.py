# pyright: reportPrivateUsage=false
"""Hot leads: what counts, the alert, the team's own replies, and the reminder."""

from dataclasses import replace
from datetime import timedelta

from connect.integrations.ports import InboxMessage
from connect.modules.outreach.domain.agent import Settings
from connect.modules.outreach.domain.alerts import is_hot, same_link
from connect.modules.outreach.tests.fakes import TENANT, World
from connect.modules.outreach.tests.test_sending import _ready

BOOKING = "https://cal.example.test/pat/intro"


async def _world(**settings: object) -> World:
    world = World()
    values: dict[str, object] = {"notify_emails": ["owner@example.com"], "booking_url": BOOKING}
    values.update(settings)
    await _ready(world, leads=1, **values)
    await world.sender.run(TENANT, administrator=True)
    world.advance(minutes=30)
    return world


def _lead(world: World):  # type: ignore[no-untyped-def]
    return next(iter(world.leads.rows.values()))


def _reply(world: World, snippet: str, **changes: object) -> None:
    values: dict[str, object] = {
        "message_id": f"in-{len(world.google.inbox)}",
        "thread_id": "thread-1",
        "from_address": _lead(world).email,
        "subject": "Re: Quick question",
        "snippet": snippet,
        "received_at": world.now,
        "automatic": False,
    }
    values.update(changes)
    world.google.inbox.append(InboxMessage(**values))  # type: ignore[arg-type]


def test_what_counts_as_hot_is_the_organizations_choice() -> None:
    default = Settings()
    assert is_hot("interested", default)
    assert is_hot("question", default)
    assert not is_hot("not_now", default)
    every = replace(default, hot_on=("any_reply",))
    assert is_hot("not_now", every) and is_hot("other", every)
    for never in ("opt_out", "not_interested", "out_of_office", "bounce", "team"):
        assert not is_hot(never, every)


def test_the_booking_link_is_recognised_however_it_was_clicked() -> None:
    assert same_link("https://CAL.example.test/pat/intro/?utm=x#top", BOOKING)
    assert not same_link("https://cal.example.test/pat/other", BOOKING)
    assert not same_link("", BOOKING)


async def test_a_hot_reply_stops_sam_and_alerts_the_team_from_connect_answer() -> None:
    world = await _world()
    _reply(world, "Yes, interested. Can we talk tomorrow?")
    assert (await world.reader.check(TENANT)).hot == 1
    [alert] = world.notifier.sent
    to, subject, body = alert
    assert to == "owner@example.com"
    assert subject.startswith("Hot lead: Lead0")
    assert "Can we talk tomorrow?" in body
    assert "/app/sam?tab=hot" in body
    [hot] = await world.reader.handoffs(TENANT, include_returned=False)
    assert hot.reason in ("interested", "call_request")
    assert hot.notified_at is not None
    assert _lead(world).status == "replied"


async def test_a_reply_that_is_not_hot_under_the_rules_is_not_handed_over() -> None:
    world = await _world(hot_on=["interested"])
    _reply(world, "What does it cost to start?")
    await world.reader.check(TENANT)
    assert await world.reader.handoffs(TENANT, include_returned=False) == []
    assert world.notifier.sent == []
    assert _lead(world).status == "replied"


async def test_any_reply_can_be_made_hot() -> None:
    world = await _world(hot_on=["any_reply"])
    _reply(world, "Thanks.")
    await world.reader.check(TENANT)
    assert len(await world.reader.handoffs(TENANT, include_returned=False)) == 1


async def test_no_alert_when_nobody_asked_for_one() -> None:
    world = await _world(notify_emails=[])
    _reply(world, "Yes, interested!")
    await world.reader.check(TENANT)
    assert len(await world.reader.handoffs(TENANT, include_returned=False)) == 1
    assert world.notifier.sent == []


async def test_a_click_on_the_booking_link_makes_the_lead_hot() -> None:
    world = await _world()
    [send] = world.sends.rows.values()
    world.advance(minutes=10)
    desk = world.tracking
    desk = type(desk)(
        sends=world.sends,
        events=world.events,
        agents=world.agents,
        hot=world.hot,
        clock=lambda: world.now,
    )
    await desk.record(
        TENANT, send.id, kind="click", url=BOOKING + "?ref=email", user_agent="Mozilla Chrome"
    )
    [hot] = await world.reader.handoffs(TENANT, include_returned=False)
    assert hot.reason == "booking_click"
    assert "clicked your booking link" in world.notifier.sent[0][1]
    # A scanner opening every link does not count.
    world.handoffs.rows.clear()
    world.leads.rows[_lead(world).id] = replace(_lead(world), status="active")
    await desk.record(TENANT, send.id, kind="click", url=BOOKING, user_agent="Proofpoint scanner")
    assert await world.reader.handoffs(TENANT, include_returned=False) == []


async def test_the_teams_own_reply_is_seen_and_ends_the_waiting() -> None:
    world = await _world()
    _reply(world, "Yes, interested!")
    await world.reader.check(TENANT)
    world.advance(hours=2)
    world.google.sent_box.append(
        InboxMessage(
            message_id="team-1",
            thread_id="thread-1",
            from_address="pat@mailbox.example.test",
            subject="Re: Quick question",
            snippet="Great, how about Tuesday at 10?",
            received_at=world.now,
            automatic=False,
        )
    )
    await world.reader.check(TENANT)
    [hot] = await world.reader.handoffs(TENANT, include_returned=False)
    assert hot.status == "accepted"
    assert hot.team_replied_at == world.now
    team = await world.reader.replies(TENANT, kind="team")
    assert len(team) == 1 and team[0].snippet.startswith("Great, how about")
    # No reminder once someone has answered.
    world.advance(days=2)
    await world.reader.check(TENANT)
    assert len(world.notifier.sent) == 1


async def test_sams_own_emails_in_the_sent_folder_are_not_the_teams() -> None:
    world = await _world()
    [send] = world.sends.rows.values()
    world.google.sent_box.append(
        InboxMessage(
            message_id=send.provider_message_id,
            thread_id="thread-1",
            from_address="pat@mailbox.example.test",
            subject=send.subject,
            snippet="Hi Lead0",
            received_at=world.now,
            automatic=False,
        )
    )
    await world.reader.check(TENANT)
    assert await world.reader.replies(TENANT, kind="team") == []
    assert _lead(world).status == "active"


async def test_the_team_writing_first_stops_sam_with_that_lead() -> None:
    world = await _world()
    world.google.sent_box.append(
        InboxMessage(
            message_id="team-2",
            thread_id="thread-1",
            from_address="pat@mailbox.example.test",
            subject="Re: Quick question",
            snippet="Following up personally.",
            received_at=world.now,
            automatic=False,
        )
    )
    await world.reader.check(TENANT)
    assert _lead(world).status == "replied"


async def test_a_hot_lead_nobody_answers_gets_one_reminder_after_a_day() -> None:
    world = await _world()
    _reply(world, "Yes, interested!")
    await world.reader.check(TENANT)
    world.advance(hours=23)
    await world.reader.check(TENANT)
    assert len(world.notifier.sent) == 1
    world.advance(hours=2)
    await world.reader.check(TENANT)
    assert len(world.notifier.sent) == 2
    assert world.notifier.sent[1][1].startswith("Still waiting")
    world.advance(days=3)
    await world.reader.check(TENANT)
    assert len(world.notifier.sent) == 2


async def test_accepting_by_hand_counts_as_answered() -> None:
    world = await _world()
    _reply(world, "Yes, interested!")
    await world.reader.check(TENANT)
    [hot] = await world.reader.handoffs(TENANT, include_returned=False)
    await world.reader.update_handoff(TENANT, hot.id, action="accept", meeting_at=None)
    world.advance(days=2)
    await world.reader.check(TENANT)
    assert len(world.notifier.sent) == 1
    assert timedelta is not None


async def test_a_reminder_goes_out_even_when_replies_cannot_be_read() -> None:
    from dataclasses import replace as swap

    world = await _world()
    _reply(world, "Yes, interested!")
    await world.reader.check(TENANT)
    # The person later withdraws permission to read the mailbox.
    world.mailboxes.rows[TENANT] = swap(world.mailboxes.rows[TENANT], can_read=False)
    world.advance(hours=25)
    result = await world.reader.check(TENANT)
    assert result.reason == "Reading replies was not approved."
    assert [subject for _, subject, _ in world.notifier.sent][-1].startswith("Still waiting")
