"""Sending: the checks before a run, what each message carries, the limits, and the rules
that keep a lead from getting two copies or an email they asked not to get."""

import email
import re
from email.message import EmailMessage
from email.policy import default
from uuid import UUID

import pytest

from connect.integrations.ports import MailboxAuthError, MailRejected
from connect.modules.outreach.application.unsubscribe import mask, parse_token
from connect.modules.outreach.domain.agent import clean_settings
from connect.modules.outreach.domain.lead import clean_lead
from connect.modules.outreach.domain.sending import compose, footer, local_day
from connect.modules.outreach.domain.template import clean_template
from connect.modules.outreach.tests.fakes import (
    API,
    MEMBER,
    NOW,
    OTHER,
    OWNER,
    TENANT,
    World,
)
from connect.platform.common.errors import (
    ConflictError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.security.secrets import SecretBox, generate_key

MAILING = "14440 Cherry Lane Ct\nSuite 115\nLaurel, MD 20707"


def _settings(**changes: object):  # type: ignore[no-untyped-def]
    values: dict[str, object] = {
        "agent_name": "Sam",
        "business_name": "Example Supply Co",
        "from_name": "Pat Example",
        "reply_to": "pat@example.com",
        "mailing_address": MAILING,
        "time_zone": "America/New_York",
        "mode": "manual",
        "test_mode": False,
        "test_address": "tests@example.com",
        "follow_up_gap_days": 3,
        "max_touches": 5,
        "daily_cap": 25,
        "window_start": "08:00",
        "window_end": "17:00",
    }
    values.update(changes)
    return clean_settings(**values)  # type: ignore[arg-type]


async def _ready(world: World, *, leads: int = 3, **settings: object) -> None:
    """Sam set up, a mailbox connected, an email saved, and some leads."""
    desk = await world.hired()
    await desk.update_settings(OWNER, TENANT, _settings(**settings))
    await desk.save_template(
        OWNER,
        TENANT,
        clean_template(subject="Quick question, {{firstName}}", body="Hi {{firstName}},\n\nHello."),
    )
    for number in range(leads):
        await desk.add_lead(
            TENANT,
            clean_lead(
                email=f"lead{number}@example.com",
                first_name=f"Lead{number}",
                last_name="",
                company="Acme",
            ),
        )
    await world.connect_mailbox()


def _message(raw: bytes) -> EmailMessage:
    parsed = email.message_from_bytes(raw, policy=default)
    assert isinstance(parsed, EmailMessage)
    return parsed


def _body(raw: bytes) -> str:
    body = _message(raw).get_body(preferencelist=("plain",))
    assert body is not None
    # Mail uses CRLF line endings. The tests read it with plain newlines.
    return str(body.get_content()).replace("\r\n", "\n")


# What the message looks like


def test_a_message_has_the_right_addresses_and_survives_unusual_characters() -> None:
    raw = compose(
        from_address="pat@mailbox.example.test",
        from_name='Pat "The Closer" Müller',
        to="lead@example.com",
        subject="Café & more: Müller",
        body="Hello ☕",
        reply_to="reply@example.com",
        foot="Example Co\n1 Main St",
        unsubscribe_url="https://x.test/u/abc",
    )
    message = _message(raw)
    assert message["From"].addresses[0].addr_spec == "pat@mailbox.example.test"
    assert message["From"].addresses[0].display_name == 'Pat "The Closer" Müller'
    assert message["To"].addresses[0].addr_spec == "lead@example.com"
    assert message["Subject"] == "Café & more: Müller"
    assert message["Reply-To"].addresses[0].addr_spec == "reply@example.com"
    assert message["List-Unsubscribe"] == "<https://x.test/u/abc>"
    assert message["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    text = _body(raw)
    assert text.startswith("Hello ☕")
    assert "-- \nExample Co\n1 Main St" in text


def test_a_subject_with_a_line_break_cannot_add_headers() -> None:
    with pytest.raises(ValidationError):
        compose(
            from_address="pat@mailbox.example.test",
            from_name="Pat",
            to="lead@example.com",
            subject="Hi\r\nBcc: someone@else.test",
            body="Hello",
        )


def test_the_footer_names_the_sender_the_address_and_the_way_out() -> None:
    text = footer(
        business_name="Example Co", mailing_address=MAILING, unsubscribe_url="https://x.test/u/1"
    )
    assert text.splitlines()[0] == "Example Co"
    assert "Laurel, MD 20707" in text
    assert text.endswith("To stop getting emails from us: https://x.test/u/1")


def test_the_daily_limit_counts_from_midnight_where_the_business_is() -> None:
    start, end = local_day(NOW, "America/New_York")
    assert (start.isoformat(), end.isoformat()) == (
        "2026-11-17T05:00:00+00:00",
        "2026-11-18T05:00:00+00:00",
    )
    # Across the clock change the day is 25 hours long, not 24.
    spring = local_day(NOW.replace(month=3, day=8, hour=12), "America/New_York")
    assert (spring[1] - spring[0]).total_seconds() == 23 * 3600


# What is in the way


async def test_the_overview_says_what_is_missing() -> None:
    world = World()
    await (await world.hired()).update_settings(
        OWNER, TENANT, _settings(mailing_address="", business_name="")
    )
    blockers = (await world.sender.overview(TENANT)).blockers
    assert "Write the email first." in blockers
    assert "Connect your mailbox first." in blockers
    assert any("business name" in item for item in blockers)
    assert any("mailing address" in item for item in blockers)


async def test_test_mode_asks_for_a_test_address_and_skips_the_mailing_address() -> None:
    world = World()
    await world.hired()
    # Test mode with no address cannot even be saved, so make it blank another way.
    world.agents.rows[TENANT] = world.agents.rows[TENANT].__class__(
        tenant_id=TENANT,
        hired_at=NOW,
        hired_by=OWNER.user_id,
        settings=_settings(test_mode=True, test_address="", mailing_address=""),
    )
    blockers = (await world.sender.overview(TENANT)).blockers
    assert any("test emails go to" in item for item in blockers)
    assert not any("mailing address" in item for item in blockers)


async def test_nothing_sends_until_the_checks_pass() -> None:
    world = World()
    await world.hired()
    with pytest.raises(ConflictError, match="Write the email first"):
        await world.sender.run(TENANT, administrator=True)
    with pytest.raises(ConflictError):
        await world.sender.send_test(TENANT)
    assert world.google.sent == []


# The test email


async def test_a_test_email_goes_to_the_test_address_with_no_way_to_unsubscribe_a_lead() -> None:
    world = World()
    await _ready(world, test_mode=True)
    result = await world.sender.send_test(TENANT)
    assert result.to_address == "tests@example.com"
    message = _message(world.google.sent[0])
    assert message["To"].addresses[0].addr_spec == "tests@example.com"
    assert message["Subject"] == "[TEST] Quick question, Lead0"
    assert message["List-Unsubscribe"] is None
    assert "Nothing was sent to your leads" in _body(world.google.sent[0])
    # Nobody was contacted: every lead is still waiting, and the test was recorded.
    assert (await world.sender.overview(TENANT)).waiting == 3
    (record,) = world.sends.rows.values()
    # Tied to the lead it was written for, so its opens and replies can be tried out.
    assert (record.is_test, record.status) == (True, "sent")
    assert record.lead_id == world.leads.rows[record.lead_id].id  # type: ignore[index]


async def test_a_test_email_works_before_there_are_any_leads() -> None:
    world = World()
    await _ready(world, leads=0, test_mode=True)
    await world.sender.send_test(TENANT)
    assert "Alex" in _message(world.google.sent[0])["Subject"]


async def test_a_member_can_send_a_test_but_only_an_administrator_can_send_to_leads() -> None:
    world = World()
    await _ready(world, test_mode=True)
    await world.sender.send_test(TENANT)
    with pytest.raises(PermissionDeniedError):
        await world.sender.run(TENANT, administrator=MEMBER.administrator)


# Running to leads


async def test_test_mode_sends_a_few_samples_to_the_test_address_and_contacts_nobody() -> None:
    world = World()
    await _ready(world, leads=5, test_mode=True)
    result = await world.sender.run(TENANT, administrator=True)
    assert (result.sent, result.test) == (3, True)
    for raw in world.google.sent:
        message = _message(raw)
        assert message["To"].addresses[0].addr_spec == "tests@example.com"
        assert message["List-Unsubscribe"] is None
        assert "lead0@example.com" not in raw.decode()
    overview = await world.sender.overview(TENANT)
    assert (overview.waiting, overview.sent_today) == (5, 0)


async def test_a_real_run_sends_each_lead_one_email_with_address_and_working_unsubscribe() -> None:
    world = World()
    await _ready(world, leads=2)
    result = await world.sender.run(TENANT, administrator=True)
    assert (result.sent, result.failed, result.skipped, result.stopped) == (2, 0, 0, "")
    first = _message(world.google.sent[0])
    assert first["From"].addresses[0].addr_spec == "pat@mailbox.example.test"
    assert first["From"].addresses[0].display_name == "Pat Example"
    assert first["To"].addresses[0].addr_spec == "lead0@example.com"
    assert first["Subject"] == "Quick question, Lead0"
    text = _body(world.google.sent[0])
    assert "Hi Lead0," in text and "Laurel, MD 20707" in text
    link = re.search(r"https://\S+", text)
    assert link is not None and link.group(0).startswith(f"{API}/api/v1/outreach/unsubscribe/")
    assert first["List-Unsubscribe"] == f"<{link.group(0)}>"
    # The link names that lead, and unsubscribing through it stops that lead only.
    named = parse_token(world.secrets, link.group(0).rsplit("/", 1)[1])
    assert named is not None and named[0] == TENANT
    assert world.leads.rows[named[1]].email == "lead0@example.com"
    overview = await world.sender.overview(TENANT)
    assert (overview.waiting, overview.sent_today, overview.remaining_today) == (0, 2, 23)


async def test_running_again_does_not_email_the_same_lead_twice() -> None:
    world = World()
    await _ready(world, leads=2)
    await world.sender.run(TENANT, administrator=True)
    again = await world.sender.run(TENANT, administrator=True)
    assert (again.sent, again.skipped) == (0, 0)
    assert len(world.google.sent) == 2


async def test_the_daily_limit_holds_until_the_next_day() -> None:
    world = World()
    await _ready(world, leads=3, daily_cap=2)
    assert (await world.sender.run(TENANT, administrator=True)).sent == 2
    assert (await world.sender.overview(TENANT)).remaining_today == 0
    with pytest.raises(ConflictError, match="Today's limit of 2"):
        await world.sender.run(TENANT, administrator=True)
    world.advance(days=1)
    assert (await world.sender.run(TENANT, administrator=True)).sent == 1
    assert (await world.sender.overview(TENANT)).waiting == 0


async def test_a_lead_is_saved_as_sending_and_committed_before_google_is_called() -> None:
    world = World()
    await _ready(world, leads=1)
    await world.sender.run(TENANT, administrator=True)
    # The first commit holds the send as `sending`, before Google was called; the next
    # holds the result.
    assert world.saved_states[-2] == ["sending"]
    assert world.saved_states[-1] == ["sent"]


async def test_a_send_that_may_have_gone_is_never_repeated() -> None:
    world = World()
    await _ready(world, leads=1)
    lead = next(iter(world.leads.rows.values()))
    # The process stopped after saving the send and before it heard back from Google.
    from connect.modules.outreach.domain.sending import Send

    await world.sends.begin(
        Send(
            id=UUID(int=1),
            tenant_id=TENANT,
            lead_id=lead.id,
            touch=1,
            to_address=lead.email,
            subject="x",
            status="sending",
            is_test=False,
            provider_message_id="",
            error="",
            created_at=NOW,
            finished_at=None,
        )
    )
    assert (await world.sender.run(TENANT, administrator=True)).sent == 0
    assert world.google.sent == []
    assert (await world.sender.overview(TENANT)).sent_today == 1


async def test_a_lead_who_unsubscribed_or_asked_not_to_be_contacted_is_never_emailed() -> None:
    world = World()
    await _ready(world, leads=3)
    ids = list(world.leads.rows)
    await world.desk.set_do_not_contact(TENANT, ids[0], stop=True)
    assert await world.unsubscribe.confirm(TENANT, ids[1]) is True
    result = await world.sender.run(TENANT, administrator=True)
    assert result.sent == 1
    assert _message(world.google.sent[0])["To"].addresses[0].addr_spec == "lead2@example.com"


async def test_a_lead_with_a_blank_the_email_needs_is_left_out_and_counted() -> None:
    world = World()
    await _ready(world, leads=1)
    await world.desk.add_lead(
        TENANT, clean_lead(email="nameless@example.com", first_name="", last_name="", company="")
    )
    result = await world.sender.run(TENANT, administrator=True)
    assert (result.sent, result.skipped) == (1, 1)
    assert all("nameless" not in raw.decode() for raw in world.google.sent)


# When Google says no


async def test_one_refused_message_does_not_stop_the_others() -> None:
    world = World()
    await _ready(world, leads=3)
    world.google.send_errors = [None, MailRejected("no"), None]
    result = await world.sender.run(TENANT, administrator=True)
    assert (result.sent, result.failed, result.stopped) == (2, 1, "")
    failed = [item for item in world.sends.rows.values() if item.status == "failed"]
    assert len(failed) == 1
    # A failed email does not count against the limit, and the lead can be tried again
    # once the first wait (15 minutes) is over.
    assert (await world.sender.overview(TENANT)).sent_today == 2
    assert (await world.sender.overview(TENANT)).waiting == 1
    world.advance(minutes=15)
    assert (await world.sender.run(TENANT, administrator=True)).sent == 1


async def test_google_being_unavailable_stops_the_run_and_leaves_the_rest_waiting() -> None:
    world = World()
    await _ready(world, leads=3)
    world.google.send_errors = [None, ServiceUnavailableError("Google is limiting sending.")]
    result = await world.sender.run(TENANT, administrator=True)
    assert (result.sent, result.stopped) == (1, "Google is limiting sending.")
    assert len(world.google.sent) == 1
    assert (await world.sender.overview(TENANT)).waiting == 2
    assert (await world.mailbox.status(TENANT)).state == "connected"


async def test_a_revoked_connection_stops_sending_until_someone_connects_again() -> None:
    world = World()
    await _ready(world, leads=3)
    world.google.send_errors = [MailboxAuthError("Connect your Google account again.")]
    result = await world.sender.run(TENANT, administrator=True)
    assert (result.sent, result.stopped) == (0, "Connect your Google account again.")
    assert (await world.mailbox.status(TENANT)).state == "needs_reconnect"
    assert any(
        "Connect your mailbox again" in item
        for item in (await world.sender.overview(TENANT)).blockers
    )
    with pytest.raises(ConflictError, match="Connect your mailbox again"):
        await world.sender.run(TENANT, administrator=True)
    # Connecting again brings it back.
    await world.connect_mailbox()
    assert (await world.sender.run(TENANT, administrator=True)).sent == 3


# Unsubscribing


async def test_an_unsubscribe_token_cannot_be_made_up_or_moved_to_another_lead() -> None:
    world = World()
    await _ready(world, leads=2)
    one, two = list(world.leads.rows)
    await world.sender.run(TENANT, administrator=True)
    link = re.search(r"https://\S+", _body(world.google.sent[0]))
    assert link is not None
    token = link.group(0).rsplit("/", 1)[1]
    assert parse_token(world.secrets, token) == (TENANT, one)
    swapped = token.replace(one.hex, two.hex)
    assert parse_token(world.secrets, swapped) is None
    assert parse_token(SecretBox(generate_key()), token) is None
    assert parse_token(world.secrets, "nonsense") is None


async def test_unsubscribing_stops_that_lead_for_good_and_twice_is_harmless() -> None:
    world = World()
    await _ready(world, leads=2)
    one, two = list(world.leads.rows)
    found = await world.unsubscribe.lookup(TENANT, one)
    assert found is not None
    assert (found.masked_address, found.business_name) == (
        "l****@example.com",
        "Example Supply Co",
    )
    assert await world.unsubscribe.confirm(TENANT, one) is True
    assert await world.unsubscribe.confirm(TENANT, one) is True
    assert world.leads.rows[one].status == "unsubscribed"
    assert world.leads.rows[two].status == "active"
    # Adding the address again does not bring them back.
    with pytest.raises(ConflictError):
        await world.desk.add_lead(
            TENANT,
            clean_lead(email="lead0@example.com", first_name="Lead0", last_name="", company=""),
        )
    again = await world.unsubscribe.lookup(TENANT, one)
    assert again is not None and again.already_stopped is True


async def test_a_lead_stopped_for_another_reason_stays_stopped_other_tenants_untouched() -> None:
    world = World()
    await _ready(world, leads=1)
    lead = next(iter(world.leads.rows))
    await world.desk.set_do_not_contact(TENANT, lead, stop=True)
    await world.unsubscribe.confirm(TENANT, lead)
    assert world.leads.rows[lead].status == "do_not_contact"
    assert await world.unsubscribe.confirm(OTHER, lead) is False
    assert await world.unsubscribe.lookup(OTHER, lead) is None


def test_the_address_on_the_page_is_hidden() -> None:
    assert mask("pat@example.com") == "p**@example.com"
    assert mask("a@example.com") == "a*@example.com"
