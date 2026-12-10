# pyright: reportPrivateUsage=false
"""Replies: what each one means, what it does to the lead, and the Hot leads list."""

from datetime import timedelta
from typing import Any

import pytest
from structlog.testing import capture_logs

from connect.integrations.ports import InboxMessage, MailboxAuthError, ReadDenied
from connect.modules.outreach.domain.replies import classify, lead_status_after
from connect.modules.outreach.domain.template import clean_template
from connect.modules.outreach.tests.fakes import OWNER, TENANT, World
from connect.modules.outreach.tests.test_sending import _ready
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)


def _kind(snippet: str, *, subject: str = "Re: Quick question", sender: str = "lee@acme.test"):  # type: ignore[no-untyped-def]
    return classify(from_address=sender, subject=subject, snippet=snippet, automatic=False)


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Yes, I'm interested. Tell me more.", "interested"),
        ("Not interested, thanks.", "not_interested"),
        ("Can we schedule a call on Thursday?", "call_request"),
        ("Please remove me from your list.", "opt_out"),
        ("Stop emailing me or I will report you for spam.", "opt_out"),
        ("This is spam and I will contact my lawyer.", "complaint"),
        ("Not now, try again next quarter.", "not_now"),
        ("I no longer work at Acme.", "wrong_person"),
        ("How does the pricing work?", "interested"),
        ("What does it cost to start?", "question"),
        ("Thanks.", "other"),
    ],
)
def test_what_a_reply_means(text: str, kind: str) -> None:
    assert _kind(text) == kind


def test_a_bounce_and_an_out_of_office_are_recognised() -> None:
    assert _kind("The address was not found.", sender="mailer-daemon@googlemail.com") == "bounce"
    assert _kind("", subject="Delivery Status Notification (Failure)") == "bounce"
    assert _kind("I am away until Monday.", subject="Out of Office") == "out_of_office"
    assert (
        classify(from_address="a@b.test", subject="Hi", snippet="Thanks!", automatic=True)
        == "auto_reply"
    )


def test_only_automatic_replies_leave_the_sequence_running() -> None:
    assert lead_status_after("out_of_office") is None
    assert lead_status_after("auto_reply") is None
    assert lead_status_after("interested") == "replied"
    assert lead_status_after("bounce") == "bounced"
    assert lead_status_after("opt_out") == "unsubscribed"
    assert lead_status_after("complaint") == "unsubscribed"


async def _sent_world(*, leads: int = 1) -> World:
    world = World()
    await _ready(world, leads=leads)
    await world.sender.run(TENANT, administrator=True)
    world.advance(minutes=30)
    return world


def _reply(world: World, number: int, snippet: str, **changes: object) -> None:
    lead = sorted(world.leads.rows.values(), key=lambda item: item.email)[number]
    values: dict[str, object] = {
        "message_id": f"in-{number}-{len(world.google.inbox)}",
        "thread_id": f"thread-{number + 1}",
        "from_address": lead.email,
        "subject": "Re: Quick question",
        "snippet": snippet,
        "received_at": world.now,
        "automatic": False,
    }
    values.update(changes)
    world.google.inbox.append(InboxMessage(**values))  # type: ignore[arg-type]


async def test_a_reply_stops_the_leads_follow_ups_and_is_counted_once() -> None:
    world = await _sent_world()
    await world.desk.save_follow_up(
        TENANT, 2, clean_template(subject="Following up", body="Hi {{firstName}}.")
    )
    _reply(world, 0, "Thanks for reaching out, but we are fine.")
    result = await world.reader.check(TENANT)
    assert (result.found, result.stopped) == (1, 1)
    assert next(iter(world.leads.rows.values())).status == "replied"

    world.advance(days=5)
    assert (await world.sender.run(TENANT, administrator=True)).sent == 0
    # Looking again finds nothing new.
    assert (await world.reader.check(TENANT)).found == 0
    assert len(world.replies.rows) == 1


async def test_an_interested_reply_becomes_a_hot_lead_once() -> None:
    world = await _sent_world()
    _reply(world, 0, "Yes, interested. Can we talk tomorrow?")
    result = await world.reader.check(TENANT)
    assert result.hot == 1
    [hot] = await world.reader.handoffs(TENANT, include_returned=False)
    assert hot.status == "new"
    assert hot.what_they_said.startswith("Yes, interested") or hot.what_they_said == ""
    _reply(world, 0, "Also, what about pricing?")
    await world.reader.check(TENANT)
    assert len(await world.reader.handoffs(TENANT, include_returned=False)) == 1


async def test_an_out_of_office_does_not_stop_the_sequence() -> None:
    world = await _sent_world()
    _reply(world, 0, "I am away until Monday.", subject="Out of Office", automatic=True)
    result = await world.reader.check(TENANT)
    assert (result.found, result.stopped) == (1, 0)
    assert next(iter(world.leads.rows.values())).status == "active"


async def test_a_bounce_and_an_opt_out_stop_for_good() -> None:
    world = await _sent_world(leads=2)
    _reply(world, 0, "Address not found.", from_address="mailer-daemon@googlemail.com")
    _reply(world, 1, "Please remove me from your list.")
    await world.reader.check(TENANT)
    statuses = {lead.email: lead.status for lead in world.leads.rows.values()}
    assert statuses == {"lead0@example.com": "bounced", "lead1@example.com": "unsubscribed"}


async def test_messages_that_are_not_replies_to_sam_are_ignored() -> None:
    world = await _sent_world()
    _reply(world, 0, "Hello", thread_id="some-other-thread")
    _reply(world, 0, "Hello again", from_address="pat@mailbox.example.test")
    assert (await world.reader.check(TENANT)).found == 0
    assert world.replies.rows == {}


async def test_a_reply_older_than_the_email_is_ignored() -> None:
    world = await _sent_world()
    _reply(world, 0, "Interested!", received_at=world.now - timedelta(days=2))
    assert (await world.reader.check(TENANT)).found == 0


async def test_a_permanent_stop_is_never_undone_by_a_reply() -> None:
    world = await _sent_world()
    lead = next(iter(world.leads.rows.values()))
    await world.leads.set_status(TENANT, lead.id, "unsubscribed", now=world.now)
    _reply(world, 0, "Yes, interested!")
    await world.reader.check(TENANT)
    assert next(iter(world.leads.rows.values())).status == "unsubscribed"


async def test_nothing_is_checked_until_the_person_approved_reading() -> None:
    world = await _sent_world()
    world.mailboxes.rows[TENANT] = _without_reading(world)
    assert (await world.reader.check(TENANT)).reason == "Reading replies was not approved."


def _without_reading(world: World):  # type: ignore[no-untyped-def]
    from dataclasses import replace

    return replace(world.mailboxes.rows[TENANT], can_read=False)


async def test_google_refusing_to_read_switches_reading_off_but_not_sending() -> None:
    world = await _sent_world()
    world.google.read_error = ReadDenied("Sam is not allowed to see replies.")
    assert (await world.reader.check(TENANT)).reason == "Reading replies was not approved."
    stored = world.mailboxes.rows[TENANT]
    assert stored.can_read is False
    assert stored.state == "connected"


async def test_a_broken_connection_asks_for_a_new_sign_in() -> None:
    world = await _sent_world()
    world.google.read_error = MailboxAuthError("Connect again.")
    await world.reader.check(TENANT)
    assert world.mailboxes.rows[TENANT].state == "needs_reconnect"


def _sent_folder_fails(world: World, error: Exception) -> None:
    real = world.google.inbox_since

    def reading(**kwargs: Any) -> list[InboxMessage]:
        if kwargs.get("folder") == "sent":
            raise error
        return real(**kwargs)

    world.google.inbox_since = reading  # type: ignore[method-assign]


async def test_a_sent_folder_that_cannot_be_reached_leaves_the_check_to_do_again() -> None:
    world = await _sent_world()
    before = world.mailboxes.rows[TENANT].replies_checked_at
    _sent_folder_fails(world, ServiceUnavailableError("Google could not be reached."))
    # The background pass hears of it, and the window is read again next time.
    with pytest.raises(ServiceUnavailableError):
        await world.reader.check(TENANT)
    assert world.mailboxes.rows[TENANT].replies_checked_at == before


async def test_a_sent_folder_that_may_not_be_read_is_logged_and_the_check_goes_on() -> None:
    world = await _sent_world()
    _reply(world, 0, "Thanks for reaching out, but we are fine.")
    _sent_folder_fails(world, MailboxAuthError("The sent folder may not be read."))
    with capture_logs() as logs:
        result = await world.reader.check(TENANT)
    assert result.found == 1
    assert world.mailboxes.rows[TENANT].replies_checked_at is not None
    assert {
        "event": "outreach.team_replies_unread",
        "tenant_id": str(TENANT),
        "error": "MailboxAuthError",
        "log_level": "warning",
    } in logs


async def test_no_check_before_anything_was_sent() -> None:
    world = World()
    await _ready(world)
    result = await world.reader.check(TENANT)
    assert result.reason.startswith("No emails have gone out yet")
    # Nothing to fix: it is news, not a problem.
    assert result.problem is False


async def _test_mode_world() -> World:
    world = World()
    await _ready(world, leads=1, test_mode=True)
    await world.sender.run(TENANT, administrator=True)
    world.advance(minutes=30)
    return world


async def test_a_reply_to_a_test_email_is_shown_but_changes_nothing() -> None:
    world = await _test_mode_world()
    [send] = world.sends.rows.values()
    _reply(
        world,
        0,
        "Yes, interested. Can we talk tomorrow?",
        thread_id=send.thread_id,
        from_address="tests@example.com",
        subject=f"Re: {send.subject}",
    )
    result = await world.reader.check(TENANT)
    assert (result.found, result.test, result.stopped, result.hot) == (1, 1, 0, 0)
    [reply] = await world.reader.replies(TENANT, kind=None)
    assert reply.is_test and reply.kind == "interested"
    assert next(iter(world.leads.rows.values())).status == "active"
    assert world.handoffs.rows == {}


async def test_a_reply_to_a_test_email_from_the_own_mailbox_counts_but_its_copy_does_not() -> None:
    world = await _test_mode_world()
    [send] = world.sends.rows.values()
    own = world.mailboxes.rows[TENANT].address
    # The test email arriving in the business's own inbox is not a reply.
    _reply(world, 0, "Hi Lee", thread_id=send.thread_id, from_address=own, subject=send.subject)
    assert (await world.reader.check(TENANT)).found == 0
    _reply(
        world,
        0,
        "ok received",
        thread_id=send.thread_id,
        from_address=own,
        subject=f"RE: {send.subject}",
    )
    result = await world.reader.check(TENANT)
    assert (result.found, result.test) == (1, 1)


async def test_a_message_from_the_own_mailbox_on_a_real_email_is_still_ignored() -> None:
    world = await _sent_world()
    own = world.mailboxes.rows[TENANT].address
    _reply(world, 0, "Following up", from_address=own, subject="Re: Quick question")
    assert (await world.reader.check(TENANT)).found == 0


# Logging a reply by hand, and working Hot leads


async def test_a_reply_can_be_logged_by_hand() -> None:
    world = await _sent_world()
    lead = next(iter(world.leads.rows.values()))
    await world.reader.log(TENANT, lead.id, "interested")
    assert next(iter(world.leads.rows.values())).status == "replied"
    assert len(await world.reader.handoffs(TENANT, include_returned=False)) == 1
    with pytest.raises(ValidationError):
        await world.reader.log(TENANT, lead.id, "nonsense")
    with pytest.raises(ValidationError):
        await world.reader.log(TENANT, lead.id, "bounce")


async def _hot(world: World):  # type: ignore[no-untyped-def]
    lead = next(iter(world.leads.rows.values()))
    await world.reader.log(TENANT, lead.id, "call_request")
    return (await world.reader.handoffs(TENANT, include_returned=False))[0], lead


async def test_a_hot_lead_can_be_accepted_scheduled_and_won() -> None:
    world = await _sent_world()
    hot, _ = await _hot(world)
    assert (
        await world.reader.update_handoff(TENANT, hot.id, action="accept", meeting_at=None)
    ).status == ("accepted")
    with pytest.raises(ValidationError):
        await world.reader.update_handoff(TENANT, hot.id, action="schedule", meeting_at=None)
    when = world.now + timedelta(days=2)
    scheduled = await world.reader.update_handoff(
        TENANT, hot.id, action="schedule", meeting_at=when
    )
    assert (scheduled.status, scheduled.meeting_at) == ("scheduled", when)
    assert (
        await world.reader.update_handoff(TENANT, hot.id, action="won", meeting_at=None)
    ).status == "won"
    with pytest.raises(ConflictError):
        await world.reader.update_handoff(TENANT, hot.id, action="lost", meeting_at=None)


async def test_sending_a_hot_lead_back_lets_sam_carry_on() -> None:
    world = await _sent_world()
    await world.desk.save_follow_up(
        TENANT, 2, clean_template(subject="Hi", body="Hello {{firstName}}.")
    )
    hot, lead = await _hot(world)
    assert world.leads.rows[lead.id].status == "replied"
    await world.reader.update_handoff(TENANT, hot.id, action="return", meeting_at=None)
    assert world.leads.rows[lead.id].status == "active"
    assert await world.reader.handoffs(TENANT, include_returned=False) == []
    assert len(await world.reader.handoffs(TENANT, include_returned=True)) == 1
    world.advance(days=4)
    assert (await world.sender.run(TENANT, administrator=True)).sent == 1


async def test_an_unknown_hot_lead_or_action_is_refused() -> None:
    world = await _sent_world()
    hot, _ = await _hot(world)
    with pytest.raises(ValidationError):
        await world.reader.update_handoff(TENANT, hot.id, action="explode", meeting_at=None)
    with pytest.raises(NotFoundError):
        await world.reader.update_handoff(TENANT, OWNER.user_id, action="accept", meeting_at=None)
