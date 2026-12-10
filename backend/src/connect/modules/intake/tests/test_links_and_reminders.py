"""Fixes after batch 5: the patient link's expiry and a new link, the reminder the day before
the setup, the pages of documents filed from another fax, and the appeal packet's page
count. All data is invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse
from uuid import UUID

import pytest

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.engine import SETUP_REMINDER, link_kind
from connect.modules.intake.application.patient import EXPIRED, LinkTerms, PatientDesk
from connect.modules.intake.domain.case import Case, Resolution, RuleCheck
from connect.modules.intake.domain.contact_hours import day_before, still_day_before
from connect.modules.intake.domain.messages import Consent, SentMessage
from connect.modules.intake.domain.orders import Document
from connect.modules.intake.domain.review import evidence, relabel
from connect.modules.intake.domain.workflow import Settings, clean_settings
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.common.errors import (
    ConflictError,
    PermissionDeniedError,
    ValidationError,
)

CONSENT = Consent(text=True, phone="5550100142")
DOB = "03/04/1957"
ADMIN = Actor(USER, administrator=True)


def _desk(world: World, link: LinkTerms | None) -> PatientDesk:
    return PatientDesk(
        world.store, world.engine, now=lambda: world.clock, outside=world.outside, link=link
    )


async def _registered(world: World) -> Case:
    """An order waiting for the patient to register, with consent on file."""
    case = await world.one()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.patient_id is not None
    await world.patients.save_consent(TENANT, case.patient_id, CONSENT)
    item = world.open_item(case)
    await world.engine.resolve(TENANT, item.id, Resolution("retry", {}), by=USER)
    case = world.case(case)
    assert (case.stage, case.waiting_for) == ("registration", "patient")
    return case


# ---- the patient link's expiry -----------------------------------------------------------


def test_days_a_patient_link_works_is_a_setting_from_1_to_90() -> None:
    assert Settings().patient_link_days == 30
    assert clean_settings(Settings(patient_link_days=1))
    assert clean_settings(Settings(patient_link_days=90))
    for wrong in (0, 91):
        with pytest.raises(ValidationError, match="between 1 and 90"):
            clean_settings(Settings(patient_link_days=wrong))


async def test_a_link_carries_its_expiry_from_the_client_setting() -> None:
    world = World()
    world.set_settings(patient_link_days=5)
    case = await _registered(world)
    texts = [sent.body for sent in world.outbox.all("text") if "/p/register/" in sent.body]
    assert texts, "the registration link was sent"
    link = next(word for word in texts[-1].split() if "/p/register/" in word)
    expires = int(parse_qs(urlparse(link).query)["e"][0])
    assert expires == int((world.clock + timedelta(days=5)).timestamp())
    assert world.case(case).stage == "registration"


async def test_a_link_before_its_time_works_and_after_it_shows_only_the_expiry() -> None:
    world = World()
    world.set_settings(callback_phone="5550100100")
    case = await _registered(world)
    fresh = _desk(world, LinkTerms(world.clock + timedelta(days=1)))
    page = await fresh.page(TENANT, case.id, "register")
    assert page.link_state == "" and page.open and page.steps
    _page, journey = await fresh.verify(TENANT, case.id, "register", birth_date=DOB)
    assert journey.first_name

    stale = _desk(world, LinkTerms(world.clock - timedelta(seconds=1)))
    page = await stale.page(TENANT, case.id, "register")
    assert page.link_state == "expired" and not page.open
    assert page.phone == "5550100100"
    # Nothing of the order: no progress and no steps.
    assert page.steps == () and page.progress == "" and page.progress_label == ""
    with pytest.raises(PermissionDeniedError, match="expired"):
        await stale.verify(TENANT, case.id, "register", birth_date="01/01/1960")
    # An expired link never counts a wrong date of birth.
    assert (TENANT, case.id) not in world.store.guards
    assert EXPIRED == "This link has expired. Please call the office for a new one."


async def test_a_link_in_the_old_format_works_until_30_days_after_the_order() -> None:
    world = World()
    case = await _registered(world)
    assert case.order_id is not None
    order = world.store.orders[case.order_id]
    old = _desk(world, LinkTerms(None))
    world.clock = order.created_at + timedelta(days=30) - timedelta(minutes=1)
    assert (await old.page(TENANT, case.id, "register")).link_state == ""
    world.clock = order.created_at + timedelta(days=30)
    assert (await old.page(TENANT, case.id, "register")).link_state == "expired"
    with pytest.raises(PermissionDeniedError, match="expired"):
        await old.feedback(TENANT, case.id, rating=5)


async def test_a_link_stops_when_the_order_is_closed_except_the_feedback_link() -> None:
    world = World()
    case = await _registered(world)
    await world.store.save_case(replace(world.case(case), state="closed"))
    desk = _desk(world, LinkTerms(world.clock + timedelta(days=10)))
    page = await desk.page(TENANT, case.id, "register")
    assert page.link_state == "stopped" and page.steps == ()
    with pytest.raises(PermissionDeniedError, match="closed"):
        await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    with pytest.raises(PermissionDeniedError):
        await desk.register(
            TENANT,
            case.id,
            birth_date=DOB,
            phone="",
            email="",
            consent_text=False,
            consent_email=False,
        )
    await desk.feedback(TENANT, case.id, rating=4)
    assert "The patient rated the setup 4 out of 5." in world.said(case)


async def test_a_link_stops_when_the_order_is_cancelled() -> None:
    world = World()
    case = await _registered(world)
    assert case.order_id is not None
    order = world.store.orders[case.order_id]
    await world.store.save_order(replace(order, state="cancelled"))
    desk = _desk(world, LinkTerms(world.clock + timedelta(days=10)))
    assert (await desk.page(TENANT, case.id, "register")).link_state == "stopped"


async def test_staff_send_a_new_link_on_the_timeline_with_consent_and_levels() -> None:
    world = World()
    case = await _registered(world)
    assert link_kind(case) == "registration_link"
    before = len(world.outbox.all("text"))
    world.later(days=40)
    # Inside the contact hours, so it goes now.
    world.clock = world.clock.replace(hour=15, minute=0)
    timeline = await world.messages.new_link(TENANT, ADMIN, case.id)
    assert len(world.outbox.all("text")) == before + 1
    newest = timeline[0]
    assert newest.kind == "registration_link" and newest.scheduled_by == USER
    assert newest.status in ("sent", "delivered")
    body = world.outbox.all("text")[-1].body
    link = next(word for word in body.split() if "/p/register/" in word)
    expires = int(parse_qs(urlparse(link).query)["e"][0])
    assert expires == int((world.clock + timedelta(days=30)).timestamp())
    assert "A person sent the patient a new link" in " ".join(world.said(case))

    # Shadow sends nothing, as for any message a person sends.
    world.set_settings(
        autonomy={**world.store.agents[TENANT].settings.autonomy, "scheduling_assistant": "shadow"}
    )
    with pytest.raises(ValidationError, match="Shadow"):
        await world.messages.new_link(TENANT, ADMIN, case.id)
    # No consent: nothing is sent.
    world.set_settings(autonomy={**world.store.agents[TENANT].settings.autonomy})
    assert case.patient_id is not None
    await world.patients.save_consent(TENANT, case.patient_id, Consent())
    with pytest.raises(ValidationError, match="consent"):
        await world.messages.new_link(TENANT, ADMIN, case.id)
    # A closed order gets no link.
    await world.store.save_case(replace(world.case(case), state="closed"))
    with pytest.raises(ConflictError):
        await world.messages.new_link(TENANT, ADMIN, case.id)


# ---- the reminder the day before the setup ------------------------------------------------


def test_the_day_before_is_the_start_of_the_contact_hours_or_now_if_later() -> None:
    zone = "America/New_York"
    # A setup on Friday 27 November 2026 at 08:00 New York time (13:00 UTC).
    setup = datetime(2026, 11, 27, 13, 0, tzinfo=UTC)
    early = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
    assert day_before(setup, early, "08:00", "20:00", zone) == datetime(
        2026, 11, 26, 13, 0, tzinfo=UTC
    )
    during = datetime(2026, 11, 26, 18, 0, tzinfo=UTC)
    assert day_before(setup, during, "08:00", "20:00", zone) == during
    # After 20:00 on the day before, or on the day itself, it is too late.
    assert (
        day_before(setup, datetime(2026, 11, 27, 1, 0, tzinfo=UTC), "08:00", "20:00", zone) is None
    )
    assert (
        day_before(setup, datetime(2026, 11, 27, 12, 0, tzinfo=UTC), "08:00", "20:00", zone) is None
    )
    assert still_day_before(setup, during, "20:00", zone)
    assert not still_day_before(setup, datetime(2026, 11, 27, 12, 0, tzinfo=UTC), "20:00", zone)


async def _confirmed(world: World, *, reminder: bool) -> Case:
    """An order with a confirmed setup at least three days ahead."""
    case = await _registered(world)
    case = await world.engine.event(TENANT, case.id, "registered")
    assert (case.stage, case.waiting_for) == ("schedule", "setup")
    desk = _desk(world, None)
    _page, journey = await desk.verify(TENANT, case.id, "schedule", birth_date=DOB)
    slot = next(s for s in journey.slots if s.starts_at > world.clock + timedelta(days=3))
    await desk.setup(
        TENANT,
        case.id,
        "schedule",
        birth_date=DOB,
        kind="clinic",
        starts_at=slot.starts_at,
        address="",
        reminder=reminder,
    )
    item = world.open_item(world.case(case))
    await world.engine.resolve(TENANT, item.id, Resolution("confirm_time", {}), by=USER)
    return world.case(case)


def _reminders(world: World, case: Case) -> list[SentMessage]:
    return [
        m
        for m in world.store.message_rows.values()
        if m.case_id == case.id and m.kind == "setup_reminder"
    ]


def _reminder_texts(world: World) -> list[str]:
    return [s.body for s in world.outbox.all("text") if "your setup is tomorrow" in s.body]


async def test_the_reminder_is_sent_once_the_day_before_inside_the_hours() -> None:
    world = World()
    case = await _confirmed(world, reminder=True)
    planned = [m for m in world.store.message_rows.values() if m.kind == "setup_reminder"]
    assert len(planned) == 1 and planned[0].status == "scheduled"
    assert planned[0].key.startswith(SETUP_REMINDER)
    send_at = planned[0].send_at
    assert send_at is not None
    booked = next(iter(world.store.appointment_rows.values()))
    assert send_at.astimezone(UTC).date() < booked.starts_at.astimezone(UTC).date()
    # Advancing the case again plans nothing more.
    await world.engine.advance(TENANT, case.id)
    assert len(_reminders(world, case)) == 1

    await world.engine.run_due(TENANT)
    assert _reminder_texts(world) == []
    world.clock = send_at + timedelta(minutes=5)
    await world.engine.run_due(TENANT)
    await world.engine.run_due(TENANT)
    texts = _reminder_texts(world)
    assert len(texts) == 1
    assert "E0601" not in texts[0] and "Sample Health" not in texts[0]
    row = next(m for m in world.store.message_rows.values() if m.kind == "setup_reminder")
    assert row.status in ("sent", "delivered")


async def test_no_reminder_without_the_tick() -> None:
    world = World()
    case = await _confirmed(world, reminder=False)
    assert _reminders(world, case) == []


async def test_a_cancelled_or_changed_setup_gets_no_stale_reminder() -> None:
    world = World()
    case = await _confirmed(world, reminder=True)
    booked = next(iter(world.store.appointment_rows.values()))
    await world.store.save_appointment(replace(booked, status="cancelled"))
    planned = next(m for m in world.store.message_rows.values() if m.kind == "setup_reminder")
    assert planned.send_at is not None
    world.clock = planned.send_at + timedelta(minutes=5)
    await world.engine.run_due(TENANT)
    assert _reminder_texts(world) == []
    row = world.store.message_rows[planned.id]
    assert row.status == "cancelled" and "changed or was cancelled" in row.problem
    assert world.case(case).stage == "schedule"


async def test_the_reminder_checks_consent_when_it_goes() -> None:
    world = World()
    case = await _confirmed(world, reminder=True)
    assert case.patient_id is not None
    await world.patients.save_consent(TENANT, case.patient_id, Consent())
    planned = next(m for m in world.store.message_rows.values() if m.kind == "setup_reminder")
    assert planned.send_at is not None
    world.clock = planned.send_at + timedelta(minutes=5)
    await world.engine.run_due(TENANT)
    assert _reminder_texts(world) == []
    assert world.store.message_rows[planned.id].status == "no_consent"


# ---- pages of documents filed from another fax ---------------------------------------------


async def _filed(world: World) -> tuple[Case, Case]:
    """An order, and a second fax for the same products filed on it. The second fax adds
    the length of need, which the order did not have."""
    first = await world.one(CPAP_FAX.replace("   Length of need: 99", ""))
    text = CPAP_FAX.replace("Length of need: 99", "Length of need: 13")
    second = await world.one(text)
    assert second.state == "closed" and second.filed_on == first.order_id
    return world.case(first), second


async def test_documents_and_values_filed_from_another_fax_keep_that_fax() -> None:
    world = World()
    first, second = await _filed(world)
    assert second.fax_id != first.fax_id
    own = [d for d in first.documents if d.fax_id is None]
    filed = [d for d in first.documents if d.fax_id is not None]
    assert own and filed and all(d.fax_id == second.fax_id for d in filed)
    need = next(v for v in first.values if v.name == "length_of_need")
    assert need.fax_id == second.fax_id

    by_fax = await world.desk.fax_pages(TENANT, first.id)
    assert [fax_id for fax_id, _text in by_fax] == [first.fax_id, second.fax_id]
    places = await world.desk.places(TENANT, first.id)
    index = first.values.index(need)
    place = next(p for p in places if p.index == index)
    assert place.fax_id == second.fax_id and place.page == need.page
    # A value from the order's own fax is placed on its own fax.
    dob = first.values.index(next(v for v in first.values if v.name == "patient_dob"))
    assert next(p for p in places if p.index == dob).fax_id == first.fax_id


def test_evidence_and_page_types_use_the_source_fax() -> None:
    second = UUID(int=99)
    case_documents = (
        Document("prescription", (1,)),
        Document("study", (2,)),
        Document("study", (1, 2), second),
    )
    case = _bare_case(case_documents)
    found = evidence(RuleCheck("document", "study", "The sleep study", ("E0601",), True), case)
    assert found.pages == (2, 1, 2)
    assert found.page_faxes == (None, second, second)
    assert found.fax_id is None
    # Classifying page 1 of the order's own fax leaves the filed fax's pages alone.
    changed = relabel(case_documents, 1, "chart_notes")
    assert Document("study", (1, 2), second) in changed
    assert Document("chart_notes", (1,)) in changed


def _bare_case(documents: tuple[Document, ...]) -> Case:
    return Case(
        id=UUID(int=1),
        tenant_id=TENANT,
        fax_id=UUID(int=2),
        number="IN-1",
        part=1,
        kind="new_order",
        documents=documents,
        stage="qualify",
        state="running",
        created_at=datetime(2026, 11, 23, tzinfo=UTC),
        updated_at=datetime(2026, 11, 23, tzinfo=UTC),
    )


async def test_an_older_order_without_the_source_keeps_todays_behaviour() -> None:
    world = World()
    first, _second = await _filed(world)
    # As stored before the source was kept: no fax on any document or value.
    old = replace(
        first,
        documents=tuple(replace(d, fax_id=None) for d in first.documents),
        values=tuple(replace(v, fax_id=None) for v in first.values),
    )
    await world.store.save_case(old)
    by_fax = await world.desk.fax_pages(TENANT, first.id)
    assert [fax_id for fax_id, _text in by_fax] == [first.fax_id]
    places = await world.desk.places(TENANT, first.id)
    assert all(place.fax_id == first.fax_id for place in places)
