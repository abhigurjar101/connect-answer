"""The order status form sent to the doctor and filed back by its reference, the two
courtesy texts, the record of every message, and messages a person sends later."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.integrations.ports import DocumentText
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.forms import clean_reference
from connect.modules.intake.domain.messages import Consent, SentMessage
from connect.modules.intake.domain.orders import Patient
from connect.modules.intake.infrastructure.simulators import TextWords
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, World
from connect.platform.common.errors import ConflictError, PermissionDeniedError, ValidationError
from connect.platform.messaging.business_events import OutboxBusinessEvents

FIRST_PAGE = CPAP_FAX.split("\f")[0]
CONSENT = Consent(text=True, phone="5550100142")
ADMIN = Actor(USER, administrator=True)
UUID_PATIENT = UUID("77777777-7777-4777-8777-777777777777")


def _returned(reference: str) -> str:
    """The office's reply: the order status form on top, then the sleep study. The form
    names the patient by initials only, so it could not be matched to a patient."""
    return (
        f"ORDER STATUS - ACTION NEEDED\nReference {reference}\nPatient: T.S.\n"
        "\fSLEEP STUDY\nAHI: 22 events per hour\n"
    )


async def _known_patient(world: World, consent: Consent = CONSENT) -> Patient:
    """The fax's patient already on file, with the consent given."""
    scratch = World()
    await scratch.one(FIRST_PAGE)
    details = scratch.patient(next(iter(scratch.contact_store.rows))).details
    patient = Patient(UUID_PATIENT, TENANT, details, NOW)
    await world.patients.add(patient)
    await world.patients.save_consent(TENANT, patient.id, consent)
    return patient


def _timeline(world: World, case: Case) -> list[SentMessage]:
    return sorted(
        (m for m in world.store.message_rows.values() if m.case_id == case.id),
        key=lambda m: m.created_at,
    )


def _kinds(world: World, case: Case) -> list[tuple[str, str, str]]:
    return [(m.kind, m.channel, m.status) for m in _timeline(world, case)]


# ---- the order status form ---------------------------------------------------------------


async def test_the_doctor_request_carries_the_order_status_form_with_a_random_reference() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    assert (case.stage, case.waiting_for) == ("documents", "doctor")
    reference = case.form_reference
    assert clean_reference(reference) == reference
    for part in (str(case.id), case.number, "ORD", "IN-"):
        assert part not in reference
    request = world.outbox.all("fax")[0]
    assert request.attachment is not None
    assert request.attachment.content_type == "application/pdf"
    assert request.attachment.name == f"order-status-{reference}.pdf"
    assert request.attachment.data.startswith(b"%PDF")
    assert reference in request.body
    assert ("doctor_request", "fax", "sent") in _kinds(world, case)
    assert "Request faxed to the doctor with the order status form." in world.said(case)


async def test_the_same_form_can_be_downloaded_from_the_order() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    name, data = await world.messages.form(TENANT, case.id)
    assert name == f"order-status-{case.form_reference}.pdf" and data.startswith(b"%PDF")


async def test_a_form_for_an_order_with_nothing_to_ask_is_refused_and_gets_a_reference() -> None:
    world = World()
    case = await world.one(CPAP_FAX)
    with pytest.raises(ValidationError, match="Nothing is asked"):
        await world.messages.form(TENANT, case.id)


async def test_a_returned_form_is_filed_on_its_order_by_the_printed_reference() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    patients = len(world.contact_store.rows)
    filed = await world.one(_returned(case.form_reference))
    assert filed.state == "closed" and filed.filed_on == case.order_id
    resumed = world.case(case)
    assert resumed.stage == "authorization"
    # The fix: what was asked of the doctor is cleared once the order qualifies.
    assert resumed.missing == ()
    assert len(world.contact_store.rows) == patients and len(world.store.orders) == 1
    said = world.said(case)
    assert any("filed on order" in line and "by its reference" in line for line in said)
    assert not any(i.reason == "which_patient" for i in world.store.needs.values())


async def test_intelligence_is_told_the_request_went_and_the_doctor_answered() -> None:
    world = World()
    told: list[tuple[str, Mapping[str, object]]] = []

    class Outbox:
        def append(
            self,
            *,
            tenant_id: UUID | None,
            event_type: str,
            payload: Mapping[str, object],
            occurred_at: datetime,
        ) -> UUID:
            told.append((event_type, payload))
            return uuid4()

    world.engine.events = OutboxBusinessEvents(Outbox())
    case = await world.one(FIRST_PAGE)
    [sent] = [p for kind, p in told if kind == "intake.doctor_request_sent"]
    assert (sent["record_id"], sent["code"], sent["outcome"]) == (
        str(case.id),
        "doctor_request",
        "sent",
    )
    await world.one(_returned(case.form_reference))
    answered = [p for kind, p in told if kind == "intake.doctor_request_answered"]
    assert {p["code"] for p in answered} == {"returned_form", "qualified"}
    assert all(p["record_id"] == str(case.id) for p in answered)
    # One answer, one round: Connect Intelligence keeps it once, by the same key.
    assert len({p["dedupe_key"] for p in answered}) == 1
    # Ids and codes only: no fax number, no patient.
    assert "5550" not in str(told) and "T.S." not in str(told)


async def test_a_returned_form_is_found_by_its_barcode_first() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)

    class WithBarcode(TextWords):
        def read(self, *, data: bytes, content_type: str) -> DocumentText:
            return replace(super().read(data=data, content_type=content_type), barcodes=(code,))

    code = case.form_reference
    world.engine._outside = replace(world.outside, words=WithBarcode())  # pyright: ignore[reportPrivateUsage]
    reply = "ORDER STATUS\nPatient: T.S.\n\fSLEEP STUDY\nAHI: 22 events per hour\n"
    filed = await world.one(reply)
    assert filed.filed_on == case.order_id
    assert world.case(case).stage == "authorization"


async def test_an_unknown_or_closed_reference_goes_the_normal_way() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    unknown = await world.one(_returned("OS-0000-0000"))
    assert unknown.filed_on is None and unknown.state == "needs_person"
    assert unknown.reason == "confirm_field"  # the patient's name is not on the page

    world.store.cases[case.id] = replace(world.case(case), state="closed")
    closed = await world.one(_returned(case.form_reference))
    assert closed.filed_on is None


async def test_the_asked_list_is_cleared_when_a_person_says_the_documents_arrived() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    for _ in range(3):
        world.later(days=4)
        await world.engine.run_due(TENANT)
    item = world.open_item(case)
    assert item.reason == "doctor_not_responding"
    await world.engine.resolve(TENANT, item.id, Resolution("received"), by=USER)
    assert world.case(case).missing == ()


async def test_the_last_reminder_is_marked_final_on_the_timeline() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    for _ in range(2):
        world.later(days=4)
        await world.engine.run_due(TENANT)
    requests = [m for m in _timeline(world, case) if m.kind == "doctor_request"]
    assert [(m.attempt, m.final) for m in requests] == [(0, False), (1, False), (2, True)]


# ---- the two patient texts ---------------------------------------------------------------


async def test_both_texts_go_once_to_a_patient_who_agreed() -> None:
    world = World()
    await _known_patient(world)
    case = await world.one(FIRST_PAGE)
    texts = world.outbox.all("text")
    assert [t.body.split(":")[1].strip()[:20] for t in texts] == [
        "we received your ord",
        "we are waiting on yo",
    ]
    for text in texts:
        for detail in ("E0601", "CPAP", "G47", "Sample Health", "Exampleson", "sleep"):
            assert detail not in text.body
    assert _kinds(world, case) == [
        ("order_received", "text", "delivered"),
        ("doctor_request", "fax", "sent"),
        ("waiting_on_doctor", "text", "delivered"),
    ]
    for _ in range(2):
        world.later(days=4)
        await world.engine.run_due(TENANT)
    assert len(world.outbox.all("text")) == 2  # not on each reminder


async def test_no_text_without_consent_and_no_item_for_it() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    assert world.outbox.all("text") == []
    assert ("order_received", "text", "no_consent") in _kinds(world, case)
    assert ("waiting_on_doctor", "text", "no_consent") in _kinds(world, case)
    assert all(item.reason != "not_connected" for item in world.store.needs.values())
    assert any("no consent on file" in line for line in world.said(case))


async def test_no_texting_service_means_nothing_sent_and_no_item() -> None:
    world = World()
    await _known_patient(world)
    world.use_provider(None)
    case = await world.one(FIRST_PAGE)
    assert case.stage == "documents"
    assert ("order_received", "text", "not_connected") in _kinds(world, case)
    assert not [i for i in world.store.needs.values() if i.reason == "not_connected"]
    assert any("not connected" in line for line in world.said(case))


async def test_each_text_can_be_switched_off() -> None:
    world = World()
    world.set_settings(text_order_received=False, text_waiting_on_doctor=False)
    await _known_patient(world)
    case = await world.one(FIRST_PAGE)
    assert world.outbox.all("text") == []
    assert [k for k, _c, _s in _kinds(world, case)] == ["doctor_request"]


async def test_shadow_sends_nothing_and_says_what_it_held() -> None:
    world = World(level="shadow")
    await _known_patient(world)
    case = await world.one(FIRST_PAGE)
    assert world.outbox.sent == {}
    assert ("order_received", "text", "held") in _kinds(world, case)
    assert ("doctor_request", "fax", "held") in _kinds(world, case)
    assert world.case(case).shadow


async def test_outside_the_contact_hours_a_text_waits_for_the_morning() -> None:
    world = World(clock=datetime(2026, 11, 24, 2, 0, tzinfo=UTC))  # 21:00 in New York
    await _known_patient(world)
    case = await world.one(FIRST_PAGE)
    assert world.outbox.all("text") == []
    waiting = [m for m in _timeline(world, case) if m.status == "scheduled"]
    morning = datetime(2026, 11, 24, 13, 0, tzinfo=UTC)
    assert {m.kind for m in waiting} == {"order_received", "waiting_on_doctor"}
    assert all(m.send_at == morning for m in waiting)
    assert any("waits for the contact hours" in line for line in world.said(case))
    world.clock = morning + timedelta(minutes=5)
    await world.engine.run_due(TENANT)
    assert len(world.outbox.all("text")) == 2
    assert {m.status for m in _timeline(world, case) if m.kind != "doctor_request"} == {"delivered"}


async def test_a_clients_wording_is_used_and_its_version_recorded() -> None:
    world = World()
    await world.messages.save_template(
        TENANT,
        ADMIN,
        "order_received",
        "text",
        "Hi {first_name}, {client_name} got your order. Reply STOP to stop.",
    )
    await _known_patient(world)
    case = await world.one(FIRST_PAGE)
    assert world.outbox.all("text")[0].body == (
        "Hi Testa, Sample Medical Supply got your order. Reply STOP to stop."
    )
    received = next(m for m in _timeline(world, case) if m.kind == "order_received")
    assert received.template_version == 1


# ---- templates ---------------------------------------------------------------------------


async def test_templates_are_listed_saved_refused_and_reset() -> None:
    world = World()
    listed = await world.messages.templates(TENANT)
    # 13 from batch 3, then batch 4: "setup booked" by text and email, the compliance
    # request to the doctor, and the three documents a patient signs. Batch 5: the appeal
    # letter to a payer. Then the reminder the day before the setup, by text and email.
    # Then the note on the cover sheet of a request to the doctor (the packet to a payer
    # is kept as a record only and has no wording). Wave 3: the delay notice to the
    # patient, by text and email (a starter wording, sent only when switched on).
    assert len(listed) == 25
    assert all(view.body == "" and view.version == 0 for view in listed)
    saved = await world.messages.save_template(
        TENANT, ADMIN, "follow_up", "email", "How did it go, {first_name}? {link}"
    )
    mine = next(v for v in saved if (v.kind, v.channel) == ("follow_up", "email"))
    assert (mine.version, mine.body) == (1, "How did it go, {first_name}? {link}")
    with pytest.raises(ValidationError, match="cannot go in a message to a patient"):
        await world.messages.save_template(
            TENANT, ADMIN, "follow_up", "email", "Order {order_number}"
        )
    with pytest.raises(PermissionDeniedError):
        await world.messages.save_template(
            TENANT, Actor(USER, administrator=False), "follow_up", "email", ""
        )
    reset = await world.messages.save_template(TENANT, ADMIN, "follow_up", "email", "")
    mine = next(v for v in reset if (v.kind, v.channel) == ("follow_up", "email"))
    assert (mine.version, mine.body) == (2, "")


# ---- send later ---------------------------------------------------------------------------


async def _ready(world: World) -> Case:
    await _known_patient(world)
    return await world.one(FIRST_PAGE)


async def test_a_scheduled_message_goes_when_its_time_comes() -> None:
    world = World()
    case = await _ready(world)
    before = len(world.outbox.all("text"))
    when = NOW + timedelta(hours=2)
    await world.messages.send(
        TENANT, ADMIN, case.id, kind="registration_link", channel="text", when=when
    )
    await world.engine.run_due(TENANT)
    assert len(world.outbox.all("text")) == before
    world.later(hours=3)
    await world.engine.run_due(TENANT)
    sent = world.outbox.all("text")
    assert len(sent) == before + 1 and "sign your forms here" in sent[-1].body
    row = next(m for m in _timeline(world, case) if m.kind == "registration_link")
    assert (row.status, row.scheduled_by, row.send_at) == ("delivered", USER, when)


async def test_send_now_goes_at_once() -> None:
    world = World()
    case = await _ready(world)
    timeline = await world.messages.send(
        TENANT, ADMIN, case.id, kind="follow_up", channel="text", when=None
    )
    assert timeline[0].kind == "follow_up" and timeline[0].status == "delivered"
    assert "how is your new equipment" in world.outbox.all("text")[-1].body


async def test_a_scheduled_message_can_be_cancelled_before_it_goes() -> None:
    world = World()
    case = await _ready(world)
    before = len(world.outbox.all("text"))
    await world.messages.send(
        TENANT,
        ADMIN,
        case.id,
        kind="order_confirmed",
        channel="text",
        when=NOW + timedelta(hours=1),
    )
    row = next(m for m in _timeline(world, case) if m.status == "scheduled")
    await world.messages.cancel(TENANT, ADMIN, case.id, row.id)
    world.later(hours=2)
    await world.engine.run_due(TENANT)
    assert len(world.outbox.all("text")) == before
    assert world.store.message_rows[row.id].status == "cancelled"
    with pytest.raises(ConflictError):
        await world.messages.cancel(TENANT, ADMIN, case.id, row.id)


async def test_consent_is_checked_again_when_the_message_goes() -> None:
    world = World()
    case = await _ready(world)
    before = len(world.outbox.all("text"))
    await world.messages.send(
        TENANT, ADMIN, case.id, kind="follow_up", channel="text", when=NOW + timedelta(hours=1)
    )
    await world.patients.save_consent(TENANT, UUID_PATIENT, Consent())
    world.later(hours=2)
    await world.engine.run_due(TENANT)
    assert len(world.outbox.all("text")) == before
    row = next(m for m in _timeline(world, case) if m.kind == "follow_up")
    assert row.status == "no_consent"


async def test_the_level_is_checked_again_when_the_message_goes() -> None:
    world = World()
    case = await _ready(world)
    before = len(world.outbox.all("text"))
    await world.messages.send(
        TENANT, ADMIN, case.id, kind="follow_up", channel="text", when=NOW + timedelta(hours=1)
    )
    world.set_settings(autonomy={"scheduling_assistant": "shadow"})
    world.later(hours=2)
    await world.engine.run_due(TENANT)
    assert len(world.outbox.all("text")) == before
    row = next(m for m in _timeline(world, case) if m.kind == "follow_up")
    assert row.status == "held"


async def test_a_send_is_refused_without_consent_outside_the_hours_or_in_the_past() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)  # a new patient: no consent
    with pytest.raises(ValidationError, match="no recorded consent to text"):
        await world.messages.send(
            TENANT, ADMIN, case.id, kind="follow_up", channel="text", when=None
        )
    world = World()
    case = await _ready(world)
    with pytest.raises(ValidationError, match="no recorded consent to email"):
        await world.messages.send(
            TENANT, ADMIN, case.id, kind="follow_up", channel="email", when=None
        )
    with pytest.raises(ValidationError, match="between 08:00 and 20:00"):
        await world.messages.send(
            TENANT,
            ADMIN,
            case.id,
            kind="follow_up",
            channel="text",
            when=NOW + timedelta(hours=12),
        )
    with pytest.raises(ValidationError, match="future"):
        await world.messages.send(
            TENANT, ADMIN, case.id, kind="follow_up", channel="text", when=NOW
        )
    with pytest.raises(ValidationError, match="choose a patient message"):
        await world.messages.send(
            TENANT, ADMIN, case.id, kind="doctor_request", channel="text", when=None
        )


async def test_send_now_outside_the_hours_waits_for_the_morning() -> None:
    world = World()
    case = await _ready(world)
    world.clock = datetime(2026, 11, 24, 3, 0, tzinfo=UTC)  # 22:00 in New York
    timeline = await world.messages.send(
        TENANT, ADMIN, case.id, kind="follow_up", channel="text", when=None
    )
    assert timeline[0].status == "scheduled"
    assert timeline[0].send_at == datetime(2026, 11, 24, 13, 0, tzinfo=UTC)


async def test_a_later_delivery_report_updates_the_timeline() -> None:
    world = World()
    case = await _ready(world)
    row = next(m for m in _timeline(world, case) if m.kind == "order_received")
    await world.store.save_message(replace(row, status="sent"))
    updated = await world.engine.delivery_update(TENANT, row.provider_id, "delivered")
    assert updated is not None and updated.status == "delivered"
    assert await world.engine.delivery_update(TENANT, "unknown", "failed") is None
