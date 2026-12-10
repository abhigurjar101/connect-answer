# pyright: reportPrivateUsage=false
"""Phase 0: stuck sends settled from the Sent folder (never resent), a limited number of
tries with a growing wait, audit entries without lead details, the sending days, and the
legal launch gate."""

import email
from dataclasses import replace
from datetime import timedelta
from email.policy import default
from uuid import uuid4

import pytest

from connect.integrations.ports import (
    InboxMessage,
    MailboxAuthError,
    MailRejected,
    ReadDenied,
)
from connect.modules.outreach.application.sender import SENT_LOOK
from connect.modules.outreach.domain.agent import (
    DEFAULT_SEND_DAYS,
    Settings,
    changed_fields,
    clean_send_days,
    days_text,
    legal_gaps,
)
from connect.modules.outreach.domain.checklist import build_checklist
from connect.modules.outreach.domain.retry import (
    MAX_TRIES,
    after_failure,
    stopped_reason,
    wait_after,
)
from connect.modules.outreach.domain.schedule import in_window
from connect.modules.outreach.domain.sending import NOT_IN_SENT, STUCK_AFTER, Send
from connect.modules.outreach.domain.template import clean_template
from connect.modules.outreach.tests.fakes import NOW, OWNER, TENANT, World
from connect.modules.outreach.tests.test_microsoft_mailbox import _connect
from connect.modules.outreach.tests.test_replies import _hot, _sent_world
from connect.modules.outreach.tests.test_sending import _ready, _settings
from connect.platform.common.errors import ConflictError, ServiceUnavailableError, ValidationError

# Stuck sends


class Crash(Exception):
    """The process stopping while the provider is being called."""


async def _stuck(world: World, *, leads: int = 1) -> Send:
    """A real first email left in `sending`: the process stopped during the call."""
    await _ready(world, leads=leads)
    world.google.send_errors = [Crash()]
    with pytest.raises(Crash):
        await world.sender.run(TENANT, administrator=True)
    stuck = [item for item in world.sends.rows.values() if item.status == "sending"]
    assert len(stuck) == 1
    return stuck[0]


def _sent_copy(send: Send, *, message_id: str = "gmail-1", minutes: int = 0) -> InboxMessage:
    return InboxMessage(
        message_id=message_id,
        thread_id=f"thread-of-{message_id}",
        from_address="pat@mailbox.example.test",
        subject=send.subject,
        snippet="Hi Lead0,",
        received_at=send.created_at + timedelta(minutes=minutes, seconds=3),
        automatic=False,
    )


async def test_a_send_is_left_alone_until_it_has_been_stuck_for_a_while() -> None:
    world = World()
    send = await _stuck(world)
    world.advance(minutes=10)
    result = await world.sender.sweep(TENANT)
    assert result.marked == 0
    assert world.sends.rows[send.id].status == "sending"


async def test_a_stuck_send_found_in_sent_becomes_sent_at_the_mailbox_time() -> None:
    world = World()
    send = await _stuck(world)
    copy = _sent_copy(send)
    world.google.sent_box = [copy]
    world.advance(minutes=16)
    result = await world.sender.sweep(TENANT)
    assert (result.marked, result.sent, result.failed) == (1, 1, 0)
    row = world.sends.rows[send.id]
    assert row.status == "sent"
    assert row.finished_at == copy.received_at
    assert row.provider_message_id == "gmail-1" and row.thread_id == "thread-of-gmail-1"
    # Nothing was sent again.
    assert world.google.sent == []


async def test_a_stuck_send_not_in_sent_fails_and_counts_as_a_try_but_is_not_resent() -> None:
    world = World()
    send = await _stuck(world)
    world.advance(minutes=16)
    result = await world.sender.sweep(TENANT)
    assert (result.sent, result.failed) == (0, 1)
    row = world.sends.rows[send.id]
    assert row.status == "failed" and row.error == NOT_IN_SENT
    assert send.lead_id is not None
    tries = await world.sends.tries(TENANT, send.lead_id, 1)
    assert tries is not None and tries.tries == 1
    # The sweeper itself never sends.
    assert world.google.sent == []


async def test_a_stuck_send_stays_unknown_when_the_sent_folder_cannot_be_read() -> None:
    world = World()
    send = await _stuck(world)
    world.google.read_error = ServiceUnavailableError("Google could not be reached.")
    world.advance(minutes=16)
    result = await world.sender.sweep(TENANT)
    assert (result.marked, result.waiting) == (1, 1)
    assert world.sends.rows[send.id].status == "unknown"

    # Looked at again only after a while, and settled once the folder can be read.
    world.google.read_error = None
    world.google.sent_box = [_sent_copy(send)]
    world.advance(minutes=5)
    assert (await world.sender.sweep(TENANT)).sent == 0
    world.advance(minutes=11)
    assert (await world.sender.sweep(TENANT)).sent == 1
    assert world.sends.rows[send.id].status == "sent"
    assert world.google.sent == []


async def test_a_refused_read_or_a_mailbox_that_may_not_be_read_leaves_it_unknown() -> None:
    world = World()
    send = await _stuck(world)
    world.google.read_error = ReadDenied("no reading")
    world.advance(minutes=16)
    assert (await world.sender.sweep(TENANT)).waiting == 1
    assert world.sends.rows[send.id].status == "unknown"

    stored = world.mailboxes.rows[TENANT]
    world.mailboxes.rows[TENANT] = replace(stored, can_read=False)
    world.google.read_error = None
    world.advance(minutes=16)
    assert (await world.sender.sweep(TENANT)).waiting == 1
    assert world.sends.rows[send.id].status == "unknown"


async def test_a_busy_sent_folder_is_not_taken_as_proof_it_did_not_go() -> None:
    world = World()
    send = await _stuck(world)
    # A full page of other mail: the window was not read to the end.
    world.google.sent_box = [
        replace(_sent_copy(send, message_id=f"other-{n}"), subject=f"Other {n}")
        for n in range(SENT_LOOK)
    ]
    world.advance(minutes=16)
    result = await world.sender.sweep(TENANT)
    assert (result.failed, result.waiting) == (0, 1)
    assert world.sends.rows[send.id].status == "unknown"


async def test_an_unknown_send_blocks_a_second_copy_and_the_next_step() -> None:
    world = World()
    send = await _stuck(world)
    await world.desk.save_follow_up(
        TENANT, 2, clean_template(subject="Again", body="Hi {{firstName}}, again.")
    )
    world.google.read_error = ServiceUnavailableError("down")
    world.advance(minutes=16)
    await world.sender.sweep(TENANT)
    assert world.sends.rows[send.id].status == "unknown"
    world.advance(days=5)
    result = await world.sender.run(TENANT, administrator=True)
    assert result.sent == 0
    assert world.google.sent == []
    # The database rule still refuses a second copy of that step.
    assert await world.sends.begin(replace(send, id=uuid4(), status="sending")) is False
    # And it counts against the day's limit, since it may have gone.
    day_start = send.created_at - timedelta(hours=1)
    assert await world.sends.real_between(TENANT, day_start, send.created_at + timedelta(1)) == 1


async def test_a_microsoft_send_is_found_by_the_message_id_sam_set_before_the_call() -> None:
    world = World()
    await _ready(world, leads=1)
    await world.mailbox.disconnect(TENANT, administrator=True)
    await _connect(world)
    world.microsoft.send_errors = [Crash()]
    with pytest.raises(Crash):
        await world.sender.run(TENANT, administrator=True)
    send = next(item for item in world.sends.rows.values() if item.status == "sending")
    assert send.header_id.startswith("<") and send.header_id.endswith(">")
    # Another message with the same subject is not taken for it.
    world.microsoft.sent_box = [
        replace(_sent_copy(send, message_id="<someone-else@contoso.example.test>")),
        replace(_sent_copy(send, message_id=send.header_id.upper()), thread_id=""),
    ]
    world.advance(minutes=16)
    assert (await world.sender.sweep(TENANT)).sent == 1
    row = world.sends.rows[send.id]
    assert row.status == "sent"
    assert row.provider_message_id == send.header_id == row.thread_id
    assert world.microsoft.sent == []


async def test_microsoft_sends_carry_the_saved_message_id() -> None:
    world = World()
    await _ready(world, leads=1)
    await world.mailbox.disconnect(TENANT, administrator=True)
    await _connect(world)
    await world.sender.run(TENANT, administrator=True)
    raw, _mailbox = world.microsoft.sent[0]
    message = email.message_from_bytes(raw, policy=default)
    send = next(iter(world.sends.rows.values()))
    assert str(message["Message-ID"]) == send.header_id


async def test_google_messages_are_left_as_they_were() -> None:
    world = World()
    await _ready(world, leads=1)
    await world.sender.run(TENANT, administrator=True)
    message = email.message_from_bytes(world.google.sent[0], policy=default)
    assert message["Message-ID"] is None
    assert next(iter(world.sends.rows.values())).header_id == ""


async def test_two_stuck_sends_with_one_subject_cannot_claim_the_same_message() -> None:
    world = World()
    await _ready(world, leads=2)
    world.google.send_errors = [Crash()]
    with pytest.raises(Crash):
        await world.sender.run(TENANT, administrator=True)
    first = next(item for item in world.sends.rows.values() if item.status == "sending")
    # A second one, stuck the same way a minute later, same subject.
    second = replace(
        first,
        id=uuid4(),
        lead_id=next(lead.id for lead in world.leads.rows.values() if lead.id != first.lead_id),
        created_at=first.created_at + timedelta(minutes=1),
    )
    assert await world.sends.begin(second)
    world.google.sent_box = [_sent_copy(first)]
    world.advance(minutes=17)
    result = await world.sender.sweep(TENANT)
    assert (result.sent, result.failed) == (1, 1)
    assert world.sends.rows[first.id].status == "sent"
    assert world.sends.rows[second.id].status == "failed"


# Tries


def test_the_waits_grow_and_the_third_failure_stops() -> None:
    assert [wait_after(n) for n in (1, 2, 3)] == [
        timedelta(minutes=15),
        timedelta(hours=1),
        timedelta(hours=4),
    ]
    first = after_failure(None, tenant_id=TENANT, lead_id=TENANT, touch=1, error="x", now=NOW)
    assert first.tries == 1 and not first.stopped and first.next_try_at == NOW + wait_after(1)
    second = after_failure(first, tenant_id=TENANT, lead_id=TENANT, touch=1, error="x", now=NOW)
    third = after_failure(second, tenant_id=TENANT, lead_id=TENANT, touch=1, error="No.", now=NOW)
    assert third.tries == MAX_TRIES and third.stopped
    assert third.reason == "Stopped after 3 failed tries: No."
    assert stopped_reason("") == "Stopped after 3 failed tries: the email was not accepted."


async def test_a_refused_message_is_tried_after_a_growing_wait_and_then_stops() -> None:
    world = World()
    await _ready(world, leads=1)
    lead = next(iter(world.leads.rows.values()))
    world.google.send_errors = [MailRejected("Google would not send this message.")] * 3

    assert (await world.sender.run(TENANT, administrator=True)).failed == 1
    # Not again before 15 minutes.
    world.advance(minutes=14)
    assert (await world.sender.run(TENANT, administrator=True)).failed == 0
    world.advance(minutes=1)
    assert (await world.sender.run(TENANT, administrator=True)).failed == 1
    # Then an hour.
    world.advance(minutes=59)
    assert (await world.sender.run(TENANT, administrator=True)).failed == 0
    world.advance(minutes=1)
    assert (await world.sender.run(TENANT, administrator=True)).failed == 1
    # Three failures: never again by itself, and the lead says why.
    world.advance(days=2)
    assert (await world.sender.run(TENANT, administrator=True)).failed == 0
    assert (await world.sender.overview(TENANT)).waiting == 0
    reasons = await world.sender.stopped_reasons(TENANT, [lead.id])
    assert reasons == {lead.id: "Stopped after 3 failed tries: Google would not send this message."}
    assert len([item for item in world.sends.rows.values() if item.status == "failed"]) == 3


async def test_mailbox_trouble_stops_the_run_and_does_not_use_up_tries() -> None:
    world = World()
    await _ready(world, leads=1)
    lead = next(iter(world.leads.rows.values()))
    world.google.send_errors = [ServiceUnavailableError("Google is limiting.")]
    result = await world.sender.run(TENANT, administrator=True)
    assert result.stopped
    assert await world.sends.tries(TENANT, lead.id, 1) is None
    world.google.send_errors = [MailboxAuthError("Google would not let us send.")]
    assert (await world.sender.run(TENANT, administrator=True)).stopped
    assert await world.sends.tries(TENANT, lead.id, 1) is None
    assert world.mailboxes.rows[TENANT].state == "needs_reconnect"


async def test_a_failed_test_email_does_not_count_as_a_try() -> None:
    world = World()
    await _ready(world, leads=1, test_mode=True)
    world.google.send_errors = [MailRejected("no")]
    await world.sender.run(TENANT, administrator=True)
    assert world.sends.tries_rows == {}


# Audit


async def test_audit_entries_are_written_without_lead_details() -> None:
    world = World()
    await _ready(world, leads=2)
    desk = world.desk
    lead = next(iter(world.leads.rows.values()))
    await desk.import_leads(
        TENANT, "email,first_name\nnew.person@example.com,Robin\n", by=OWNER.user_id
    )
    await desk.set_do_not_contact(TENANT, lead.id, stop=True, by=OWNER.user_id)
    await desk.save_follow_up(
        TENANT, 2, clean_template(subject="Again", body="Hi again."), by=OWNER.user_id
    )
    await world.sender.start(TENANT, administrator=True, by=OWNER.user_id)
    await world.sender.pause(TENANT, administrator=True, by=OWNER.user_id)
    await world.sender.run(TENANT, administrator=True, by=OWNER.user_id)

    actions = world.audit.actions()
    for expected in (
        "outreach.hire",
        "outreach.settings.save",
        "outreach.email.save",
        "outreach.leads.import",
        "outreach.lead.do_not_contact",
        "outreach.follow_up.save",
        "outreach.sending.start",
        "outreach.sending.pause",
        "outreach.send.run",
    ):
        assert expected in actions, expected
    entries = {entry.action: entry for entry in world.audit.entries}
    assert entries["outreach.leads.import"].detail["added"] == 1
    assert entries["outreach.send.run"].detail["sent"] == 1
    assert entries["outreach.lead.do_not_contact"].target_id == str(lead.id)
    changed = str(entries["outreach.settings.save"].detail["fields"])
    assert "mailing_address" in changed and "from_name" in changed
    # No names, addresses, subjects or settings values anywhere in the log.
    text = " ".join(
        f"{entry.target_id} {entry.detail_json()}" for entry in world.audit.entries
    ).lower()
    for personal in (
        "lead0",
        "lead1",
        "@example.com",
        "robin",
        "cherry lane",
        "pat example",
        "quick question",
    ):
        assert personal not in text, personal
    assert all(entry.actor_id == OWNER.user_id for entry in world.audit.entries)


async def test_hot_lead_decisions_are_audited() -> None:
    world = await _sent_world()
    handoff, _lead = await _hot(world)
    await world.reader.update_handoff(
        TENANT, handoff.id, action="accept", meeting_at=None, by=OWNER.user_id
    )
    entry = world.audit.entries[-1]
    assert entry.action == "outreach.handoff.update"
    assert entry.detail["action"] == "accept" and entry.detail["status"] == "accepted"
    assert entry.target_id == str(handoff.id)


def test_changed_fields_names_the_fields_only() -> None:
    before = Settings()
    after = replace(before, mailing_address="1 Main St", daily_cap=30, running=True)
    assert changed_fields(before, after) == ("mailing_address", "daily_cap")


async def test_saving_unchanged_settings_writes_no_entry() -> None:
    world = World()
    await _ready(world, leads=0)
    count = len(world.audit.entries)
    await world.desk.update_settings(OWNER, TENANT, _settings())
    assert len(world.audit.entries) == count


# Sending days


def test_the_sending_days_default_to_monday_to_friday() -> None:
    assert Settings().send_days == DEFAULT_SEND_DAYS == (0, 1, 2, 3, 4)
    assert _settings().send_days == (0, 1, 2, 3, 4)
    assert days_text(DEFAULT_SEND_DAYS) == "Monday to Friday"
    assert days_text((0, 2, 5)) == "Monday, Wednesday and Saturday"
    assert days_text((5,)) == "Saturday"
    assert days_text(tuple(range(7))) == "every day"


def test_the_sending_days_must_hold_at_least_one_real_day() -> None:
    with pytest.raises(ValidationError):
        clean_send_days([])
    with pytest.raises(ValidationError):
        clean_send_days([7])
    with pytest.raises(ValidationError):
        _settings(send_days=[])
    assert clean_send_days([5, 0, 5]) == (0, 5)


def test_the_window_follows_the_organizations_days() -> None:
    saturday = NOW.replace(day=21)  # Saturday 21 November 2026, 10:00 in New York.
    assert saturday.weekday() == 5
    assert not in_window(saturday, Settings())
    assert in_window(saturday, Settings(send_days=(5,)))
    assert not in_window(NOW, Settings(send_days=(5,)))


async def test_a_tenant_that_sends_on_saturday_gets_a_pass_on_saturday() -> None:
    world = World()
    await _ready(world, leads=2, mode="automatic", send_days=[0, 1, 2, 3, 4, 5])
    await world.sender.start(TENANT, administrator=True)
    world.now = NOW.replace(day=21)
    result = await world.sender.run_automatic(TENANT)
    assert result is not None and result.sent == 2

    other = World()
    await _ready(other, leads=2, mode="automatic")
    await other.sender.start(TENANT, administrator=True)
    other.now = NOW.replace(day=21)
    assert await other.sender.run_automatic(TENANT) is None
    assert other.google.sent == []


# The legal launch gate


def test_the_gate_names_what_the_law_needs() -> None:
    assert legal_gaps(_settings()) == ()
    gaps = legal_gaps(replace(_settings(), mailing_address="", from_name="", business_name=""))
    assert len(gaps) == 3
    assert any("mailing address" in gap for gap in gaps)
    assert any("name your emails come from" in gap for gap in gaps)
    assert any("business name" in gap for gap in gaps)


async def test_start_and_a_real_run_are_refused_without_the_postal_address() -> None:
    world = World()
    await _ready(world, leads=1, mode="automatic")
    agent = world.agents.rows[TENANT]
    world.agents.rows[TENANT] = replace(agent, settings=replace(agent.settings, mailing_address=""))
    with pytest.raises(ConflictError, match="mailing address"):
        await world.sender.start(TENANT, administrator=True)
    with pytest.raises(ConflictError, match="mailing address"):
        await world.sender.run(TENANT, administrator=True)
    assert any("mailing address" in item for item in (await world.sender.overview(TENANT)).blockers)
    assert world.google.sent == []


async def test_start_is_refused_without_the_from_name() -> None:
    world = World()
    await _ready(world, leads=1, mode="automatic", from_name="")
    with pytest.raises(ConflictError, match="name your emails come from"):
        await world.sender.start(TENANT, administrator=True)


async def test_a_running_sam_stops_sending_once_the_address_is_gone() -> None:
    world = World()
    await _ready(world, leads=2, mode="automatic")
    await world.sender.start(TENANT, administrator=True)
    agent = world.agents.rows[TENANT]
    world.agents.rows[TENANT] = replace(agent, settings=replace(agent.settings, mailing_address=""))
    assert await world.sender.run_automatic(TENANT) is None
    assert world.google.sent == []


async def test_test_mode_and_test_emails_still_work_without_the_legal_details() -> None:
    world = World()
    await _ready(world, leads=1, test_mode=True, mailing_address="", from_name="", business_name="")
    result = await world.sender.run(TENANT, administrator=True)
    assert result.test and result.sent == 1
    sent = await world.sender.send_test(TENANT)
    assert sent.to_address == "tests@example.com"
    assert len(world.google.sent) == 2


async def test_the_gate_allows_a_real_run_when_everything_is_set() -> None:
    world = World()
    await _ready(world, leads=1)
    assert (await world.sender.run(TENANT, administrator=True)).sent == 1
    message = email.message_from_bytes(world.google.sent[0], policy=default)
    # The unsubscribe link is always on a real email.
    assert message["List-Unsubscribe"]
    assert message["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"


def test_the_get_ready_step_asks_for_the_from_name_too() -> None:
    checklist = build_checklist(
        settings=replace(_settings(), from_name=""),
        active_leads=1,
        template_saved=True,
        mailbox_connected=True,
    )
    assert not checklist.ready
    assert "come from" in checklist.items[0].detail


def test_stuck_after_is_fifteen_minutes() -> None:
    assert timedelta(minutes=15) == STUCK_AFTER
