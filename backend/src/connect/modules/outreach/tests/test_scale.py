# pyright: reportPrivateUsage=false
"""Sam at scale (campaigns Phase 6), in memory: several mailboxes with their own limits,
reply reading from every mailbox, the capacity forecast, SPF, DKIM and DMARC from a fake
DNS, the auto-pause, booking events and meetings, and experiments."""

import json
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.integrations.ports import InboxMessage
from connect.modules.outreach.application.mailboxes import MailboxView
from connect.modules.outreach.domain.booking import (
    BookingRefused,
    parse_event,
    signature,
    verify,
)
from connect.modules.outreach.domain.campaign import Campaign
from connect.modules.outreach.domain.deliverability import (
    BULK_LEVEL,
    DomainAuth,
    Rates,
    SendingRules,
    dmarc_policy,
    domain_gate,
    forecast,
    has_dkim,
    has_spf,
    pause_reason,
)
from connect.modules.outreach.domain.experiments import (
    ArmStats,
    Variant,
    arm_for,
    judge,
    opening_of,
    variant_copy,
)
from connect.modules.outreach.domain.mailbox import mailbox_id_of
from connect.modules.outreach.domain.replies import Reply
from connect.modules.outreach.tests.campaign_fixture import DME, SOLD
from connect.modules.outreach.tests.fakes import (
    OWNER,
    TENANT,
    FakeTxt,
    World,
    state_of,
)
from connect.modules.outreach.tests.test_campaigns import (
    MONDAY,
    ZONE,
    _approve_all,
    _launched,
    _passes,
    _planned,
    _teach,
)
from connect.modules.outreach.tests.test_sending import _body, _message, _ready
from connect.platform.common.errors import ConflictError, ValidationError

MAIN_DOMAIN = "mailbox.example.test"
EXTRA_ADDRESS = "pat@contoso.example.test"


async def _world(**settings: object) -> World:
    world = World()
    await _ready(world, leads=0, **settings)
    world.now = MONDAY
    await _teach(world)
    return world


async def _extra(world: World, *, cap: int = 7, signature_text: str = "") -> MailboxView:
    """An extra mailbox, connected through Microsoft (the main one is Google)."""
    added = await world.extra_mailboxes.add(
        TENANT,
        administrator=True,
        by=OWNER.user_id,
        label="Sales team",
        from_name="Sales at Example",
        signature=signature_text,
        daily_cap=cap,
    )
    assert added.mailbox_id is not None
    url = await world.mailbox.start_microsoft(
        TENANT,
        administrator=True,
        user_id=OWNER.user_id,
        mailbox_type="own",
        mailbox_id=added.mailbox_id,
    )
    connected = await world.mailbox.finish_microsoft(state_of(url), "the-code")
    assert connected.address == EXTRA_ADDRESS
    return added


def _id(value: UUID | None) -> UUID:
    assert value is not None
    return value


async def _on(world: World, campaign: Campaign, mailbox_id: UUID | None) -> None:
    await world.campaigns.set_mailbox(
        TENANT, campaign.id, mailbox_id, by=OWNER.user_id, administrator=True
    )


def _sent_on(world: World, mailbox_id: UUID | None, day: date | None = None) -> int:
    return sum(
        1
        for item in world.sends.rows.values()
        if item.mailbox_id == mailbox_id
        and item.status == "sent"
        and not item.is_test
        and (day is None or item.created_at.astimezone(ZONE).date() == day)
    )


# Several mailboxes


async def test_an_extra_mailbox_is_its_own_and_the_main_one_is_unchanged() -> None:
    world = await _world()
    extra = await _extra(world)
    listed = await world.extra_mailboxes.list(TENANT)
    assert [item.label for item in listed] == ["Main mailbox", "Sales team"]
    assert listed[0].is_default and listed[0].status.address == f"pat@{MAIN_DOMAIN}"
    assert listed[1].status.state == "connected" and listed[1].status.address == EXTRA_ADDRESS
    # The main mailbox is exactly as before.
    main = await world.mailboxes.get(TENANT)
    assert main is not None and main.mailbox_id is None and main.provider == "google"
    # Another organization cannot reach this mailbox, even with its id.
    other = UUID("22222222-2222-4222-8222-222222222222")
    assert await world.directory.store(_id(extra.mailbox_id)).get(other) is None
    actions = world.audit.actions()
    assert "outreach.mailbox.add" in actions


async def test_a_campaign_picks_its_mailbox_and_the_main_one_is_the_default() -> None:
    world = await _world()
    extra = await _extra(world, signature_text="Pat, Sales team")
    dme = (await _planned(world))[DME]
    assert mailbox_id_of(dme.mailbox) is None
    await _on(world, dme, extra.mailbox_id)
    assert world.campaign_rows.rows[dme.id].mailbox == str(extra.mailbox_id)
    for position in (1, 2, 3, 4):
        await world.campaigns.use_merge_fields(TENANT, dme.id, position=position, by=OWNER.user_id)
    await _approve_all(world, dme.id)
    await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    await _passes(world, 1)
    assert world.google.sent == []
    raw, _ = world.microsoft.sent[0]
    message = _message(raw)
    assert "Sales at Example" in str(message["From"]) and EXTRA_ADDRESS in str(message["From"])
    body = _body(raw)
    # The mailbox's signature goes under the approved words, above the legal footer.
    assert "Pat, Sales team" in body
    assert body.index("Pat, Sales team") < body.index("To stop getting emails from us:")
    assert "outreach.campaign.mailbox" in world.audit.actions()


async def test_a_mailbox_limit_is_shared_by_every_campaign_on_it() -> None:
    world = await _world()
    extra = await _extra(world, cap=5)
    plan = await _planned(world)
    dme, sold = plan[DME], plan[SOLD]
    for campaign, steps in ((dme, (1, 2, 3, 4)), (sold, (1,))):
        await _on(world, campaign, extra.mailbox_id)
        for position in steps:
            await world.campaigns.use_merge_fields(
                TENANT, campaign.id, position=position, by=OWNER.user_id
            )
        await _approve_all(world, campaign.id)
        await world.campaigns.launch(TENANT, campaign.id, by=OWNER.user_id, administrator=True)
    # Five new people from one campaign and one from the other want to go today; the
    # mailbox allows five a day across both.
    for _ in range(4):
        await world.sender.run_campaigns(TENANT)
        world.advance(minutes=5)
    today = MONDAY.astimezone(ZONE).date()
    assert _sent_on(world, extra.mailbox_id, today) == 5
    assert not any(item.campaign_id == sold.id for item in world.sends.rows.values())
    # With room in the mailbox the other campaign's person goes too.
    await world.extra_mailboxes.update(
        TENANT,
        _id(extra.mailbox_id),
        administrator=True,
        by=OWNER.user_id,
        label="Sales team",
        from_name="Sales at Example",
        signature="",
        daily_cap=6,
    )
    await world.sender.run_campaigns(TENANT)
    assert _sent_on(world, extra.mailbox_id, today) == 6
    assert {item.campaign_id for item in world.sends.rows.values()} == {dme.id, sold.id}
    # The main mailbox's limit is untouched by the extra mailbox's sends.
    agent = await world.agents.get(TENANT)
    assert agent is not None
    assert await world.sender._remaining(TENANT, agent.settings) == 25


async def test_the_main_mailbox_limit_is_shared_by_the_default_sequence_and_campaigns() -> None:
    world = World()
    await _ready(world, leads=3, daily_cap=6, mode="automatic")
    world.now = MONDAY
    await _teach(world)
    dme = (await _planned(world))[DME]
    for position in (1, 2, 3, 4):
        await world.campaigns.use_merge_fields(TENANT, dme.id, position=position, by=OWNER.user_id)
    await _approve_all(world, dme.id)
    await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    await world.sender.start(TENANT, administrator=True)
    default = await world.sender.run_automatic(TENANT)
    assert default is not None and default.sent == 3
    await _passes(world, 1)
    today = MONDAY.astimezone(ZONE).date()
    # Six a day in all: three from the default sequence, three from the campaign.
    assert _sent_on(world, None, today) == 6
    assert sum(1 for item in world.sends.rows.values() if item.campaign_id == dme.id) == 3


async def test_replies_are_read_from_every_connected_mailbox() -> None:
    world = await _world()
    extra = await _extra(world)
    dme = await _launched(world)
    await _on(world, dme, extra.mailbox_id)
    await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    await _passes(world, 1)
    first = sorted(world.sends.rows.values(), key=lambda item: item.created_at)[0]
    assert first.mailbox_id == extra.mailbox_id
    world.microsoft.inbox.append(
        InboxMessage(
            message_id="<reply-1@example.test>",
            thread_id=first.thread_id,
            from_address=first.to_address,
            subject=f"Re: {first.subject}",
            snippet="Yes, tell me more.",
            received_at=world.now,
            automatic=False,
        )
    )
    result = await world.reader.check(TENANT)
    assert result.found == 1
    reply = next(iter(world.replies.rows.values()))
    assert reply.mailbox_id == extra.mailbox_id
    lead = await world.leads.get(TENANT, _id(first.lead_id))
    assert lead is not None and lead.status == "replied"


async def test_a_mailbox_a_campaign_uses_cannot_be_removed() -> None:
    world = await _world()
    extra = await _extra(world)
    dme = (await _planned(world))[DME]
    await _on(world, dme, extra.mailbox_id)
    with pytest.raises(ConflictError):
        await world.extra_mailboxes.remove(
            TENANT, _id(extra.mailbox_id), administrator=True, by=OWNER.user_id
        )
    await _on(world, dme, None)
    await world.extra_mailboxes.remove(
        TENANT, _id(extra.mailbox_id), administrator=True, by=OWNER.user_id
    )
    assert len(await world.extra_mailboxes.list(TENANT)) == 1


# The capacity forecast


async def test_the_forecast_warns_when_campaigns_need_more_than_the_limit() -> None:
    world = await _world()
    extra = await _extra(world, cap=7)
    dme = await _launched(world)
    await _on(world, dme, extra.mailbox_id)
    views = {item.label: item for item in await world.deliverability.dashboard(TENANT)}
    tight = views["Sales team"].forecast
    assert tight is not None and tight.daily_cap == 7
    assert tight.peak == 20 and tight.over_days > 0
    assert "need more than its limit of 7 a day" in tight.warning
    # The same campaign on the main mailbox (25 a day) fits.
    await _on(world, dme, None)
    views = {item.label: item for item in await world.deliverability.dashboard(TENANT)}
    roomy = views["Main mailbox"].forecast
    assert roomy is not None and roomy.peak == 20 and roomy.warning == ""


def test_the_forecast_counts_only_days_over_the_limit() -> None:
    start = date(2026, 12, 7)
    result = forecast(
        {start: 5, start + timedelta(days=1): 9, start + timedelta(days=2): 12},
        daily_cap=8,
        label="sales@example.test",
        days=3,
    )
    assert result.over_days == 2 and result.peak == 12
    assert result.peak_day == start + timedelta(days=2)
    assert result.warning.startswith("On 2 of the next 3 days")


# SPF, DKIM and DMARC


def test_dns_records_are_read_plainly() -> None:
    assert has_spf(['"v=spf1 include:_spf.google.com ~all"']) is True
    assert has_spf(["google-site-verification=abc"]) is False
    assert has_spf(None) is None
    assert dmarc_policy(["v=DMARC1; p=reject; rua=mailto:d@example.test"]) == (True, "reject")
    assert dmarc_policy([]) == (False, "")
    assert has_dkim(["v=DKIM1; k=rsa; p=MIIBIjANBg"]) is True
    assert has_dkim(["v=DKIM1; p="]) is True
    assert has_dkim(["p="]) is False


async def test_the_dashboard_checks_spf_dkim_and_dmarc_with_a_fake_dns() -> None:
    world = await _world()
    world.txt = FakeTxt(
        {
            MAIN_DOMAIN: ["v=spf1 include:_spf.google.com ~all"],
            f"google._domainkey.{MAIN_DOMAIN}": ["v=DKIM1; k=rsa; p=MIIBIjANBgkq"],
        }
    )
    main = (await world.deliverability.dashboard(TENANT))[0]
    states = {item.name: item.state for item in main.checks}
    assert states == {"SPF": "ok", "DKIM": "ok", "DMARC": "missing"}
    dmarc = next(item for item in main.checks if item.name == "DMARC")
    assert f"_dmarc.{MAIN_DOMAIN}" in dmarc.fix and "p=none" in dmarc.fix
    # Google's selector is the one looked up for a Google mailbox.
    assert f"google._domainkey.{MAIN_DOMAIN}" in world.txt.asked
    assert f"selector1._domainkey.{MAIN_DOMAIN}" not in world.txt.asked
    # Kept for the day: asked once.
    asked = len(world.txt.asked)
    await world.deliverability.dashboard(TENANT)
    assert len(world.txt.asked) == asked


async def test_microsoft_selectors_and_a_lookup_that_failed_is_unknown() -> None:
    world = await _world()
    await _extra(world)
    domain = "contoso.example.test"
    world.txt = FakeTxt(
        {
            domain: ["v=spf1 include:spf.protection.outlook.com -all"],
            f"selector2._domainkey.{domain}": ["v=DKIM1; p=MIGfMA0"],
        }
    )
    world.txt.unreachable.add(f"_dmarc.{domain}")
    extra = (await world.deliverability.dashboard(TENANT))[1]
    states = {item.name: item.state for item in extra.checks}
    assert states == {"SPF": "ok", "DKIM": "ok", "DMARC": "unknown"}
    # Not kept, so it is asked again next time.
    assert (
        await world.scale_rows.domain_auth(TENANT, domain, MONDAY.astimezone(ZONE).date()) is None
    )


async def test_the_launch_gate_warns_about_a_missing_record_without_blocking() -> None:
    world = await _world()
    world.txt = FakeTxt({MAIN_DOMAIN: ["v=spf1 ~all"]})
    dme = await _launched(world)
    view = await world.campaigns.view(TENANT, dme.id)
    assert any("missing DKIM, DMARC" in item for item in view.warnings)
    assert view.launch_gaps == ()


def test_a_missing_dmarc_blocks_only_above_the_bulk_level() -> None:
    auth = DomainAuth(spf=True, dkim=True, dmarc=False)
    warnings, gaps = domain_gate(auth, domain="example.test", daily_total=BULK_LEVEL)
    assert warnings and not gaps
    warnings, gaps = domain_gate(auth, domain="example.test", daily_total=BULK_LEVEL + 1)
    assert gaps and not warnings and "DMARC" in gaps[0]
    unknown = DomainAuth(spf=None, dkim=None, dmarc=None)
    assert domain_gate(unknown, domain="example.test", daily_total=10_000) == ((), ())


# The auto-pause


def test_auto_pause_thresholds_and_the_minimum_sample() -> None:
    rules = SendingRules()
    # Too few emails to judge, however bad.
    assert pause_reason(Rates(sends=39, bounces=20, complaints=5, unsubscribes=0), rules) == ""
    # Exactly 5 % is not over the line; more is.
    assert pause_reason(Rates(sends=40, bounces=2, complaints=0, unsubscribes=0), rules) == ""
    over = pause_reason(Rates(sends=40, bounces=3, complaints=0, unsubscribes=0), rules)
    assert over.startswith("3 of the last 40 emails bounced")
    # Complaints: 0.3 % or more.
    assert pause_reason(Rates(sends=400, bounces=0, complaints=1, unsubscribes=0), rules) == ""
    assert "complaint" in pause_reason(
        Rates(sends=300, bounces=0, complaints=1, unsubscribes=0), rules
    )
    # The organization's own limits.
    strict = SendingRules(bounce_rate=0.02, min_sends=10)
    assert pause_reason(Rates(sends=10, bounces=1, complaints=0, unsubscribes=0), strict)


async def _bounce(world: World, lead_id: UUID, mailbox_id: UUID | None) -> None:
    await world.replies.add(
        Reply(
            id=uuid4(),
            tenant_id=TENANT,
            lead_id=lead_id,
            thread_id="t",
            message_id=f"<bounce-{uuid4()}@example.test>",
            from_address="mailer-daemon@example.test",
            subject="Undeliverable",
            snippet="Address not found",
            kind="bounce",
            received_at=world.now,
            created_at=world.now,
            mailbox_id=mailbox_id,
        )
    )


async def test_too_many_bounces_pause_that_mailboxs_campaigns_until_cleared() -> None:
    world = await _world()
    extra = await _extra(world, cap=50)
    dme = await _launched(world)
    await _on(world, dme, extra.mailbox_id)
    await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    await world.scale_rows.save_rules(
        TENANT, SendingRules(bounce_rate=0.1, min_sends=10), by=OWNER.user_id, now=world.now
    )
    await _passes(world, 3)
    sent = [item for item in world.sends.rows.values() if item.status == "sent"]
    assert len(sent) >= 10
    # Under the line: nothing happens.
    await _bounce(world, _id(sent[0].lead_id), extra.mailbox_id)
    assert await world.deliverability.guard(TENANT) == 0
    # A bounce on the main mailbox does not count against this one.
    await _bounce(world, _id(sent[1].lead_id), None)
    assert await world.deliverability.guard(TENANT) == 0
    await _bounce(world, _id(sent[2].lead_id), extra.mailbox_id)
    assert await world.deliverability.guard(TENANT) == 1
    assert world.campaign_rows.rows[dme.id].state == "paused"
    actions = world.audit.actions()
    assert "outreach.mailbox.auto_pause" in actions and "outreach.campaign.auto_pause" in actions
    # The banner says what happened and what to do.
    view = next(
        item
        for item in await world.deliverability.dashboard(TENANT)
        if item.mailbox_id == extra.mailbox_id
    )
    assert view.paused and "bounced" in view.pause_reason and "Clear the pause" in view.fix
    campaign_view = await world.campaigns.view(TENANT, dme.id)
    assert any(
        "Sam paused the campaigns on this mailbox" in item for item in campaign_view.warnings
    )
    # Nothing goes, and resuming is refused, until a person clears it.
    with pytest.raises(ConflictError):
        await world.campaigns.resume(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    await world.deliverability.clear(TENANT, extra.mailbox_id, administrator=True, by=OWNER.user_id)
    await world.campaigns.resume(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    # The rates start again after the clear, so the old bounces do not pause it again.
    assert await world.deliverability.guard(TENANT) == 0
    assert world.campaign_rows.rows[dme.id].state == "live"


async def test_the_default_sequence_is_never_auto_paused() -> None:
    world = World()
    await _ready(world, leads=3, mode="automatic")
    await world.sender.start(TENANT, administrator=True)
    world.now = MONDAY
    await world.sender.run_automatic(TENANT)
    assert await world.deliverability.guard(TENANT) == 0
    agent = await world.agents.get(TENANT)
    assert agent is not None and agent.settings.running


# Booking events


def _signed(secret: str, body: Mapping[str, object], at: datetime) -> tuple[bytes, str]:
    raw = json.dumps(body).encode()
    stamp = int(at.timestamp())
    return raw, f"t={stamp},v1={signature(secret, stamp, raw)}"


async def _hook(world: World) -> str:
    status, secret = await world.meetings.rotate(TENANT, administrator=True, by=OWNER.user_id)
    assert status.configured and status.url.endswith(f"/api/v1/outreach/booking/{TENANT}")
    # The secret is in the secret store only, never in Sam's tables.
    assert world.booking_secrets.values[TENANT] == secret
    assert secret not in repr(world.scale_rows.hooks)
    return secret


async def test_a_signed_booking_event_confirms_a_meeting_once() -> None:
    world = await _world()
    dme = await _launched(world)
    await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    await _passes(world, 1)
    first = sorted(world.sends.rows.values(), key=lambda item: item.created_at)[0]
    secret = await _hook(world)
    event = {
        "event_id": "evt-1",
        "invitee_email": first.to_address.upper(),
        "start_time": "2026-12-09T15:00:00Z",
    }
    raw, header = _signed(secret, event, world.now)
    assert await world.meetings.receive(TENANT, raw, header) == "booked"
    # Replayed: the same signed request changes nothing.
    assert await world.meetings.receive(TENANT, raw, header) == "already"
    assert len(world.scale_rows.meeting_rows) == 1
    # The person is out of the campaign, and the meeting counts in the results.
    enrolment = world.campaign_rows.enrolment_rows[_id(first.enrolment_id)]
    assert (enrolment.state, enrolment.rule, enrolment.reason) == (
        "stopped",
        "meeting",
        "Meeting booked.",
    )
    await _passes(world, 10)
    assert [item.step for item in world.sends.rows.values() if item.lead_id == first.lead_id] == [1]
    report = await world.results.report(TENANT, dme.id)
    assert report.meetings == 1 and report.steps[0].meetings == 1
    assert "1 confirmed meeting" in " ".join(report.notes)


async def test_booking_events_with_a_bad_or_old_signature_are_refused() -> None:
    world = await _world()
    body = {"event_id": "evt-2", "invitee_email": "nobody@example.test"}
    raw, _ = _signed("whsec_x", body, world.now)
    # Not set up: refused.
    with pytest.raises(BookingRefused):
        await world.meetings.receive(TENANT, raw, "t=1,v1=00")
    secret = await _hook(world)
    raw, header = _signed("whsec_wrong", body, world.now)
    with pytest.raises(BookingRefused, match="does not match"):
        await world.meetings.receive(TENANT, raw, header)
    raw, header = _signed(secret, body, world.now - timedelta(minutes=10))
    with pytest.raises(BookingRefused, match="too old"):
        await world.meetings.receive(TENANT, raw, header)
    # A body changed after signing is refused.
    raw, header = _signed(secret, body, world.now)
    with pytest.raises(BookingRefused):
        await world.meetings.receive(TENANT, raw.replace(b"evt-2", b"evt-3"), header)
    # Rotating makes the old secret stop working.
    await _hook(world)
    with pytest.raises(BookingRefused):
        await world.meetings.receive(TENANT, raw, header)
    assert world.scale_rows.meeting_rows == {}


def test_a_booking_event_must_name_an_event_and_an_invitee() -> None:
    with pytest.raises(BookingRefused):
        parse_event(b'{"event_id": "", "invitee_email": "pat@example.test"}')
    with pytest.raises(BookingRefused):
        parse_event(b'{"event_id": "e", "invitee_email": "not an address"}')
    with pytest.raises(BookingRefused):
        parse_event(b"[1, 2]")
    event = parse_event(b'{"event_id": "e", "invitee_email": "Pat@Example.test"}')
    assert event.email == "pat@example.test" and event.starts_at is None
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    with pytest.raises(BookingRefused):
        verify("s", "v1=abc", b"{}", now=now)


async def test_an_unknown_invitee_changes_nothing() -> None:
    world = await _world()
    secret = await _hook(world)
    raw, header = _signed(secret, {"event_id": "e9", "invitee_email": "x@nowhere.test"}, world.now)
    assert await world.meetings.receive(TENANT, raw, header) == "unknown_person"
    assert world.scale_rows.meeting_rows == {}


async def test_mark_meeting_booked_stops_the_default_sequence() -> None:
    world = World()
    await _ready(world, leads=2, mode="automatic")
    for touch in (2, 3):
        from connect.modules.outreach.domain.template import clean_template

        await world.desk.save_follow_up(
            TENANT, touch, clean_template(subject=f"Step {touch}", body="Hi {{firstName}}.")
        )
    await world.sender.start(TENANT, administrator=True)
    world.now = MONDAY
    await world.sender.run_automatic(TENANT)
    lead = next(item for item in world.leads.rows.values() if item.email == "lead0@example.com")
    await world.meetings.mark(TENANT, lead.id, by=OWNER.user_id)
    with pytest.raises(ConflictError):
        await world.meetings.mark(TENANT, lead.id, by=OWNER.user_id)
    world.advance(days=4)
    for _ in range(5):
        await world.sender.run_automatic(TENANT)
        world.advance(hours=1)
    touches = sorted(item.touch for item in world.sends.rows.values() if item.lead_id == lead.id)
    assert touches == [1]
    others = [item.touch for item in world.sends.rows.values() if item.lead_id != lead.id]
    assert 2 in others
    assert "outreach.meeting.booked" in world.audit.actions()


# Experiments


def test_assignment_is_fixed_per_enrolment_and_splits_about_evenly() -> None:
    people = [uuid4() for _ in range(2000)]
    first = [arm_for(item) for item in people]
    assert first == [arm_for(item) for item in people]
    share = first.count("B") / len(first)
    assert 0.45 < share < 0.55


def test_a_result_is_shown_only_from_the_minimum_and_never_picks_a_winner() -> None:
    variant = Variant(
        tenant_id=TENANT,
        campaign_id=uuid4(),
        campaign_version=1,
        position=1,
        kind="subject",
        template_key=uuid4(),
        template_version=2,
        created_at=MONDAY,
    )
    early = judge(
        variant,
        ArmStats(1, "A", sends=140, replies=9, positive=3),
        ArmStats(1, "B", sends=99, replies=1, positive=0),
        min_sends=100,
    )
    assert not early.ready and early.note == "Not enough sends yet (99 of 100)."
    # Nothing but the counts so far is shown.
    assert early.a.replies == 0 and early.a.reply_rate is None
    ready = judge(
        variant,
        ArmStats(1, "A", sends=100, replies=2, positive=1),
        ArmStats(1, "B", sends=100, replies=6, positive=4),
        min_sends=100,
    )
    assert ready.ready and ready.b.reply_rate == 6.0
    assert "You choose" in ready.note and "winner" not in ready.note.lower()


def test_a_variant_changes_only_the_subject_or_the_opening() -> None:
    body = "Hi {{firstName}},\n\nWe help hospitals run DMEs.\n\nWorth a call?\n\nSincerely,\nPat"
    assert opening_of(body) == "We help hospitals run DMEs."
    subject, same = variant_copy(subject="Old", body=body, kind="subject", text="New subject")
    assert (subject, same) == ("New subject", body)
    _, changed = variant_copy(subject="Old", body=body, kind="opening", text="A new opening.")
    assert changed == body.replace("We help hospitals run DMEs.", "A new opening.")
    with pytest.raises(ValidationError):
        variant_copy(subject="Old", body=body, kind="subject", text="Old")


async def test_a_variant_is_approved_copy_sent_to_a_fixed_half_and_the_client_chooses() -> None:
    world = await _world()
    dme = await _launched(world)
    before = await world.campaign_rows.steps(TENANT, dme.id, dme.version)
    view = await world.campaigns.add_variant(
        TENANT,
        dme.id,
        position=1,
        kind="subject",
        text="A quicker question, {{company}}",
        by=OWNER.user_id,
    )
    # New copy: the Message checkpoint must be approved again before launch.
    states = {item.checkpoint: item.approved for item in view.checkpoints}
    assert states["message"] is False
    variant = (await world.campaigns.variants(TENANT, dme.id))[1]
    copy = await world.campaign_rows.template(
        TENANT, variant.template_key, variant.template_version
    )
    base = await world.campaign_rows.template(
        TENANT, before[0].template_key, before[0].template_version
    )
    assert copy is not None and base is not None
    assert copy.template_key == base.template_key and copy.version == base.version + 1
    assert copy.locked == base.locked and copy.body == base.body
    await world.campaigns.approve(TENANT, dme.id, "message", by=OWNER.user_id)
    await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    await _passes(world, 3)
    firsts = [item for item in world.sends.rows.values() if item.step == 1]
    assert firsts and {item.variant for item in firsts} <= {"A", "B"}
    for item in firsts:
        assert item.variant == arm_for(_id(item.enrolment_id))
        if item.variant == "B":
            assert item.subject.startswith("A quicker question")
        else:
            assert not item.subject.startswith("A quicker question")
    results = await world.campaigns.experiments(TENANT, dme.id)
    assert len(results) == 1 and not results[0].ready
    assert results[0].note.startswith("Not enough sends yet (")
    # The client keeps B: it becomes the email, and the experiment ends.
    await world.campaigns.choose_variant(TENANT, dme.id, position=1, keep="B", by=OWNER.user_id)
    after = await world.campaign_rows.steps(TENANT, dme.id, dme.version)
    assert (after[0].template_key, after[0].template_version) == (
        variant.template_key,
        variant.template_version,
    )
    assert await world.campaigns.variants(TENANT, dme.id) == {}
    actions = world.audit.actions()
    assert "outreach.campaign.variant" in actions and "outreach.campaign.variant_chosen" in actions


async def test_a_variant_cannot_be_added_to_a_running_campaign() -> None:
    world = await _world()
    dme = await _launched(world)
    await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    with pytest.raises(ConflictError, match="Pause the campaign first"):
        await world.campaigns.add_variant(
            TENANT, dme.id, position=1, kind="subject", text="Other", by=OWNER.user_id
        )


# The agency overview: one organization's line


async def test_the_agency_summary_counts_one_organization_only() -> None:
    world = await _world()
    extra = await _extra(world, cap=50)
    dme = await _launched(world)
    await _on(world, dme, extra.mailbox_id)
    await world.campaigns.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    await _passes(world, 1)
    world.now = MONDAY + timedelta(hours=2)
    summary = await world.agency.summary(TENANT)
    assert summary.hired and summary.live_campaigns == 1
    assert summary.sends_today == 5 and summary.paused_by_deliverability == 0
    await world.scale_rows.pause_mailbox(TENANT, str(extra.mailbox_id), reason="x", now=world.now)
    await world.campaigns.auto_pause(TENANT, extra.mailbox_id, reason="x")
    summary = await world.agency.summary(TENANT)
    assert summary.live_campaigns == 0 and summary.paused_by_deliverability == 1
    # Another organization in the same memory sees nothing of this one.
    other = await world.agency.summary(UUID("22222222-2222-4222-8222-222222222222"))
    assert not other.hired and other.sends_today == 0


# The standard-library DNS adapter (never asks a real resolver here)


def _txt_answer(ident: int, name: str, parts: list[bytes]) -> bytes:
    import struct

    labels = b"".join(bytes([len(item)]) + item.encode() for item in name.split("."))
    question = labels + b"\x00" + struct.pack(">HH", 16, 1)
    rdata = b"".join(bytes([len(item)]) + item for item in parts)
    answer = b"\xc0\x0c" + struct.pack(">HHIH", 16, 1, 300, len(rdata)) + rdata
    return struct.pack(">HHHHHH", ident, 0x8180, 1, 1, 0, 0) + question + answer


def test_a_txt_record_split_in_parts_is_read_whole() -> None:
    from connect.modules.outreach.infrastructure.dns import parse_txt

    data = _txt_answer(7, "example.test", [b"v=spf1 include:_spf.google.com", b" ~all"])
    assert parse_txt(data, 7) == (0, ["v=spf1 include:_spf.google.com ~all"])


def test_when_no_resolver_answers_the_lookup_stays_quiet_for_a_minute() -> None:
    from connect.modules.outreach.infrastructure.dns import DnsTxtLookup

    now = [100.0]
    lookup = DnsTxtLookup(nameservers=["192.0.2.1"], clock=lambda: now[0])
    asked: list[str] = []

    def down(server: str, name: str) -> tuple[int, list[str], bool]:
        asked.append(name)
        raise OSError("timed out")

    lookup._ask = down  # type: ignore[method-assign]
    assert lookup.txt("example.test") is None
    assert lookup.txt("_dmarc.example.test") is None
    assert asked == ["example.test"]
    now[0] += 61
    assert lookup.txt("_dmarc.example.test") is None
    assert asked == ["example.test", "_dmarc.example.test"]
