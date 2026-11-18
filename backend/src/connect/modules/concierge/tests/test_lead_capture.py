"""Every lead is saved, then the team is told. A failed email never loses the lead."""

from datetime import UTC, datetime, timedelta

import pytest

from connect.modules.concierge.application.commands import RequestVoiceCallCommand
from connect.modules.concierge.application.desk import ConciergeLimits, LeadDesk
from connect.modules.concierge.application.voice_call import RequestVoiceCall
from connect.modules.concierge.domain.errors import LeadDeliveryError
from connect.modules.concierge.domain.lead import CallDetails, Lead
from connect.modules.concierge.domain.slots import Slot
from connect.modules.concierge.domain.voice_call import CONSENT_VERSION
from connect.modules.concierge.tests.fakes import (
    FakeVoiceAgent,
    ManualClock,
    MemoryLeadStore,
    MemoryNotifier,
    MemoryVoiceLog,
)

NOW = datetime(2026, 11, 13, 15, 0, tzinfo=UTC)
LEAD = Lead(
    name="Test Visitor",
    email="visitor@example.test",
    phone="",
    company="Example Co",
    interest="",
    message="Please get in touch.",
)


def _desk(
    *,
    notifier: MemoryNotifier | None = None,
    store: MemoryLeadStore | None = None,
) -> tuple[LeadDesk, MemoryNotifier, MemoryLeadStore]:
    notifier = notifier or MemoryNotifier()
    store = store or MemoryLeadStore()
    return LeadDesk(notifier, store, ManualClock(NOW)), notifier, store


async def test_a_contact_form_lead_is_saved_and_the_team_is_told() -> None:
    desk, notifier, store = _desk()
    reference = await desk.submit_lead(LEAD, "contact_form")
    record = store.records[reference]
    assert record.source == "contact_form"
    assert (record.name, record.email, record.company) == (
        "Test Visitor",
        "visitor@example.test",
        "Example Co",
    )
    assert record.created_at == NOW
    assert store.notified[reference] == NOW
    assert notifier.leads == [("contact_form", LEAD)]


async def test_a_failed_email_does_not_lose_the_lead() -> None:
    desk, _, store = _desk(notifier=MemoryNotifier(fail=True))
    reference = await desk.submit_lead(LEAD, "contact_form")
    assert reference in store.records
    assert reference not in store.notified


async def test_the_visitor_sees_an_error_only_when_nothing_worked() -> None:
    desk, _, store = _desk(notifier=MemoryNotifier(fail=True), store=MemoryLeadStore(fail=True))
    with pytest.raises(LeadDeliveryError):
        await desk.submit_lead(LEAD, "contact_form")
    assert store.records == {}


async def test_a_saved_lead_goes_out_by_email_even_when_the_database_is_down() -> None:
    desk, notifier, store = _desk(store=MemoryLeadStore(fail=True))
    await desk.submit_lead(LEAD, "chat")
    assert notifier.leads == [("chat", LEAD)]
    assert store.records == {}


async def test_without_a_store_the_desk_behaves_as_before() -> None:
    desk = LeadDesk(MemoryNotifier(fail=True))
    with pytest.raises(LeadDeliveryError):
        await desk.submit_lead(LEAD, "contact_form")


async def test_a_booked_call_is_saved_as_a_lead() -> None:
    desk, notifier, store = _desk()
    slot = Slot(
        starts_at=NOW + timedelta(days=1),
        day="Fri, Nov 14",
        time="10:00 AM",
        label="Fri, Nov 14, 10:00 AM ET",
    )
    details = CallDetails(
        name="Test Visitor",
        email="visitor@example.test",
        phone="",
        company="Example Co",
        topic="Intake",
    )
    reference = await desk.request_call(slot, details)
    record = store.records[reference]
    assert record.source == "call_booking"
    assert record.interest == "Call requested: Fri, Nov 14, 10:00 AM ET"
    assert record.message == "Intake"
    assert notifier.call_requests == [(slot, details)]


async def test_a_placed_voice_call_is_also_a_lead() -> None:
    store = MemoryLeadStore()
    clock = ManualClock(NOW)
    log = MemoryVoiceLog()
    service = RequestVoiceCall(
        agent=FakeVoiceAgent(),
        log=log,
        notifier=MemoryNotifier(),
        limits=ConciergeLimits(clock),
        clock=clock,
        daily_cap=50,
        number_cooldown=timedelta(hours=12),
        lead_store=store,
    )
    await service.execute(
        RequestVoiceCallCommand(
            name="Sam",
            phone="(703) 629-7311",
            consent=True,
            consent_version=CONSENT_VERSION,
            website="",
            client_key="203.0.113.5",
        )
    )
    (call_id,) = log.records
    record = store.records[call_id]
    assert record.source == "voice_call"
    assert (record.name, record.phone) == ("Sam", "+17036297311")
    assert call_id in store.notified
