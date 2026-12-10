# pyright: reportPrivateUsage=false
"""Tracking and Results: the HTML copy, the signed links, spreadsheet safety, and the
summary email."""

import email
from dataclasses import replace
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.policy import default
from uuid import UUID, uuid4

import pytest

from connect.modules.outreach.application.tracking import (
    click_url,
    open_url,
    parse_click,
    parse_open,
)
from connect.modules.outreach.domain.report import ReportRow, csv_text, safe_cell
from connect.modules.outreach.domain.tracking import html_version, looks_automatic, safe_target
from connect.modules.outreach.tests.fakes import API, NOW, TENANT, World
from connect.modules.outreach.tests.test_sending import _ready
from connect.platform.common.errors import ConflictError, ServiceUnavailableError
from connect.platform.security.secrets import SecretBox, generate_key


def _message(raw: bytes) -> EmailMessage:
    parsed = email.message_from_bytes(raw, policy=default)
    assert isinstance(parsed, EmailMessage)
    return parsed


def _html(raw: bytes) -> str:
    part = _message(raw).get_body(preferencelist=("html",))
    assert part is not None
    return part.get_content()


def _text(raw: bytes) -> str:
    part = _message(raw).get_body(preferencelist=("plain",))
    assert part is not None
    return part.get_content()


# The HTML copy


def test_links_in_the_message_are_wrapped_and_the_footer_link_is_not() -> None:
    page = html_version(
        body="See https://example.com/a?b=1&c=2, then reply.",
        foot="Acme\nTo stop: https://api.example.test/unsub/abc",
        wrap=lambda url: f"https://track.test/?u={url}",
        pixel_url="https://track.test/pixel",
    )
    assert 'href="https://track.test/?u=https://example.com/a?b=1&amp;c=2"' in page
    assert 'href="https://api.example.test/unsub/abc"' in page
    assert 'src="https://track.test/pixel"' in page
    # The comma after the address is text, not part of the link.
    assert "</a>," in page


def test_the_html_copy_escapes_what_a_lead_or_a_name_could_inject() -> None:
    page = html_version(
        body='Hi <script>alert(1)</script> "quoted" & more',
        foot="Acme <b>Co</b>",
        wrap=None,
        pixel_url="",
    )
    assert "<script>" not in page
    assert "&lt;script&gt;" in page
    assert "<b>" not in page
    assert "<img" not in page


def test_visits_from_machines_are_told_apart() -> None:
    sent = NOW
    assert looks_automatic(user_agent="", sent_at=sent, now=sent + timedelta(hours=1))
    assert looks_automatic(
        user_agent="Mozilla/5.0 (compatible; Barracuda)",
        sent_at=sent,
        now=sent + timedelta(hours=1),
    )
    assert looks_automatic(
        user_agent="Mozilla/5.0 Chrome", sent_at=sent, now=sent + timedelta(seconds=1)
    )
    assert not looks_automatic(
        user_agent="Mozilla/5.0 (Windows NT 10.0) Chrome/120",
        sent_at=sent,
        now=sent + timedelta(minutes=5),
    )


@pytest.mark.parametrize(
    "url", ["javascript:alert(1)", "//evil.test", "ftp://x.test", "https://a.test/\nX", "", " "]
)
def test_only_plain_web_addresses_are_followed(url: str) -> None:
    assert safe_target(url) is None


def test_a_plain_web_address_is_followed() -> None:
    assert safe_target(" https://example.com/p?q=1 ") == "https://example.com/p?q=1"


# Signed links


def test_open_and_click_links_are_signed() -> None:
    secrets = SecretBox(generate_key())
    send = uuid4()
    opened = open_url(secrets, API, tenant_id=TENANT, send_id=send)
    token = opened.rsplit("/", 1)[1]
    assert parse_open(secrets, token) == (TENANT, send)
    assert parse_open(secrets, token[:-3] + "xyz") is None
    assert parse_open(SecretBox(generate_key()), token) is None
    assert parse_open(secrets, "junk") is None

    link = click_url(secrets, API, tenant_id=TENANT, send_id=send, target="https://a.test/x")
    ticket = link.split("?")[0].rsplit("/", 1)[1]
    assert parse_click(secrets, ticket, "https://a.test/x") == (TENANT, send)
    assert parse_click(secrets, ticket, "https://b.test/x") is None
    # An open link cannot be used as a click link, nor the other way round.
    assert parse_click(secrets, token, "https://a.test/x") is None
    assert parse_open(secrets, ticket) is None


# The email itself


async def _sent_world(**settings: object) -> World:
    world = World()
    await _ready(world, leads=1, **settings)
    await world.sender.run(TENANT, administrator=True)
    return world


async def test_a_real_email_has_an_html_copy_with_an_open_image_and_the_text_copy_stays_plain() -> (
    None
):
    world = World()
    await _ready(world, leads=1)
    await world.desk.save_template(
        world.agents.rows[TENANT].hired_by and _owner(),
        TENANT,
        _template("Hi {{firstName}}, details at https://example.com/info ."),
    )
    await world.sender.run(TENANT, administrator=True)
    raw = world.google.sent[0]
    page = _html(raw)
    assert "/api/v1/outreach/t/o/" in page
    assert "/api/v1/outreach/t/c/" in page
    # The unsubscribe link in the footer goes straight to the page, never through a click link.
    assert "/api/v1/outreach/unsubscribe/" in page
    assert page.count("/t/c/") == 1
    text = _text(raw)
    assert "https://example.com/info" in text
    assert "/t/c/" not in text and "/t/o/" not in text


def _owner():  # type: ignore[no-untyped-def]
    from connect.modules.outreach.tests.fakes import OWNER

    return OWNER


def _template(body: str):  # type: ignore[no-untyped-def]
    from connect.modules.outreach.domain.template import clean_template

    return clean_template(subject="Quick question, {{firstName}}", body=body)


async def test_switching_tracking_off_sends_plain_text_only() -> None:
    world = await _sent_world(track_opens=False)
    assert _message(world.google.sent[0]).get_body(preferencelist=("html",)) is None


async def test_a_test_email_is_tracked_but_cannot_unsubscribe_the_lead() -> None:
    world = World()
    await _ready(world, leads=1, test_mode=True)
    await world.sender.run(TENANT, administrator=True)
    page = _html(world.google.sent[0])
    assert "/api/v1/outreach/t/o/" in page
    assert "/unsubscribe/" not in page


async def test_the_send_test_button_is_tracked_against_the_first_waiting_lead() -> None:
    world = World()
    await _ready(world, leads=1)
    await world.sender.send_test(TENANT)
    [send] = world.sends.rows.values()
    assert send.is_test and send.lead_id is not None
    assert "/api/v1/outreach/t/o/" in _html(world.google.sent[0])


async def test_the_send_test_button_with_no_leads_has_nothing_to_track() -> None:
    world = World()
    await _ready(world, leads=0)
    await world.sender.send_test(TENANT)
    [send] = world.sends.rows.values()
    assert send.lead_id is None
    assert _message(world.google.sent[0]).get_body(preferencelist=("html",)) is None


async def test_visits_to_a_test_email_are_kept_apart_from_real_results() -> None:
    world = World()
    await _ready(world, leads=1, test_mode=True, booking_url="https://cal.test/me")
    await world.sender.run(TENANT, administrator=True)
    [send] = world.sends.rows.values()
    world.advance(minutes=5)
    assert await world.tracking.record(TENANT, send.id, kind="open", url="", user_agent="Chrome")
    assert await world.tracking.record(
        TENANT, send.id, kind="click", url="https://cal.test/me", user_agent="Chrome"
    )
    assert [event.is_test for event in world.events.rows] == [True, True]
    # A click on the booking link in a test email does not make the lead hot.
    assert world.handoffs.rows == {}
    start, end = world.now - timedelta(days=1), world.now + timedelta(days=1)
    real = await world.reports.totals(TENANT, start, end, include_scanners=False)
    assert (real.sent, real.opened, real.clicked) == (0, 0, 0)
    tried = await world.reports.totals(
        TENANT, start, end, include_scanners=False, include_test=True
    )
    assert (tried.sent, tried.opened, tried.clicked) == (1, 1, 1)


async def test_the_tracking_links_name_the_email_that_was_sent() -> None:
    world = await _sent_world()
    [send] = world.sends.rows.values()
    page = _html(world.google.sent[0])
    marker = "/api/v1/outreach/t/o/"
    token = page.split(marker)[1].split('"')[0]
    secrets = world.secrets
    assert parse_open(secrets, token) == (TENANT, send.id)


# Recording visits


async def test_only_a_real_sent_email_can_be_recorded() -> None:
    world = await _sent_world()
    [send] = world.sends.rows.values()
    assert await world.tracking.record(TENANT, send.id, kind="open", url="", user_agent="Chrome")
    assert not await world.tracking.record(
        TENANT, uuid4(), kind="open", url="", user_agent="Chrome"
    )
    assert not await world.tracking.record(
        UUID(int=5), send.id, kind="open", url="", user_agent="Chrome"
    )
    assert len(world.events.rows) == 1


async def test_a_visit_right_after_sending_is_marked_as_a_machine() -> None:
    world = await _sent_world()
    [send] = world.sends.rows.values()
    await world.tracking.record(TENANT, send.id, kind="open", url="", user_agent="Chrome")
    world.advance(minutes=10)
    await world.tracking.record(TENANT, send.id, kind="open", url="", user_agent="Chrome")
    assert [event.likely_scanner for event in world.events.rows] == [True, False]


# Spreadsheet safety


@pytest.mark.parametrize("value", ["=SUM(A1)", "+1", "-1", "@cmd", "\tx"])
def test_a_cell_that_would_run_as_a_formula_is_quoted(value: str) -> None:
    assert safe_cell(value) == "'" + value


def test_the_download_quotes_formulas_in_imported_names() -> None:
    row = ReportRow(
        lead_id=uuid4(),
        email="a@example.com",
        name='=HYPERLINK("http://evil")',
        company="Acme, Inc.",
        status="active",
        emails_sent=1,
        last_sent_at=None,
        opens=2,
        clicks=0,
        reply="",
        converted=False,
    )
    text = csv_text([row])
    lines = text.splitlines()
    assert lines[0].startswith("Email,Name,Company")
    assert "'=HYPERLINK" in lines[1]
    assert '"Acme, Inc."' in lines[1]


# The summary email


async def test_the_summary_goes_to_the_mailbox_after_the_working_day_once() -> None:
    world = await _sent_world(summary="daily")
    assert await world.summary.send(TENANT, only_if_due=True) is False  # 10:00 in New York
    world.advance(hours=8)  # 18:00
    assert await world.summary.send(TENANT, only_if_due=True) is True
    assert await world.summary.send(TENANT, only_if_due=True) is False
    summary = world.google.sent[-1]
    message = _message(summary)
    assert message["To"] == "pat@mailbox.example.test"
    assert "Emails sent: 1" in _text(summary)
    assert world.agents.rows[TENANT].settings.summary_sent_on is not None


async def test_a_due_summary_the_provider_cannot_take_fails_the_pass_and_goes_next_time() -> None:
    world = await _sent_world(summary="daily")
    world.advance(hours=8)  # 18:00
    world.google.send_errors = [ServiceUnavailableError("Google could not be reached.")]
    # The background pass hears of it (the organization then counts as failed) ...
    with pytest.raises(ServiceUnavailableError):
        await world.summary.send(TENANT, only_if_due=True)
    # ... and the summary is not marked sent, so the next pass sends it.
    assert world.agents.rows[TENANT].settings.summary_sent_on is None
    assert await world.summary.send(TENANT, only_if_due=True) is True


async def test_the_weekly_summary_waits_for_monday() -> None:
    world = await _sent_world(summary="weekly")
    world.advance(hours=8)  # Tuesday evening
    assert await world.summary.send(TENANT, only_if_due=True) is False
    world.now = datetime(2026, 11, 23, 23, 0, tzinfo=NOW.tzinfo)  # Monday 18:00 in New York
    assert await world.summary.send(TENANT, only_if_due=True) is True


async def test_no_summary_when_it_is_off_and_a_manual_one_needs_a_mailbox() -> None:
    world = await _sent_world()
    world.advance(hours=8)
    assert await world.summary.send(TENANT, only_if_due=True) is False
    assert await world.summary.send(TENANT, only_if_due=False) is True
    world.mailboxes.rows.pop(TENANT)
    with pytest.raises(ConflictError):
        await world.summary.send(TENANT, only_if_due=False)


async def test_saving_settings_keeps_the_day_the_summary_last_went() -> None:
    world = await _sent_world(summary="daily")
    world.advance(hours=8)
    await world.summary.send(TENANT, only_if_due=True)
    sent_on = world.agents.rows[TENANT].settings.summary_sent_on
    saved = replace(world.agents.rows[TENANT].settings, summary_sent_on=None, daily_cap=30)
    from connect.modules.outreach.tests.fakes import OWNER

    await world.desk.update_settings(OWNER, TENANT, saved)
    assert world.agents.rows[TENANT].settings.summary_sent_on == sent_on
