"""The patient's steps on the secure link: slots, the document version, pictures, signing,
the insurance card photo, the setup time and the payment. All data is invented."""

from __future__ import annotations

import io
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from PIL import Image

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.patient import PatientDesk
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.images import card_image, drawn_signature, sniff_image
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.domain.paperwork import typed_name, version_hash
from connect.modules.intake.domain.rules import Requirement
from connect.modules.intake.domain.setup import SlotRules, check_slot_rules, progress, slots
from connect.modules.intake.domain.templates import (
    BUILT_IN,
    PAPER_KINDS,
    SAMPLE_MARK,
    clean_template,
)
from connect.modules.intake.domain.workflow import Settings, clean_settings
from connect.modules.intake.tests.fakes import (
    NOW,
    RULES_CPAP,
    TENANT,
    USER,
    SimplePayments,
    World,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)

CONSENT = Consent(text=True, phone="5550100142")
DOB = "03/04/1957"
ADMIN = Actor(USER, administrator=True)


def _png(size: tuple[int, int] = (20, 10)) -> bytes:
    out = io.BytesIO()
    Image.new("L", size, 255).save(out, format="PNG")
    return out.getvalue()


def _jpeg() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 25), (200, 200, 200)).save(out, format="JPEG")
    return out.getvalue()


# ---- slots -------------------------------------------------------------------------------


def test_slots_follow_the_weekdays_hours_length_and_lead_days() -> None:
    # Monday 23 November 2026, 10:00 in New York.
    now = datetime(2026, 11, 23, 15, 0, tzinfo=UTC)
    found = slots(now, SlotRules(days=(1, 3), opens="08:00", closes="12:00", minutes=120), [])
    local = [s.starts_at.astimezone(UTC) for s in found]
    # Tuesday and Thursday only, from tomorrow, two slots a day: 08:00 and 10:00 (EST, UTC-5).
    assert local[:4] == [
        datetime(2026, 11, 24, 13, 0, tzinfo=UTC),
        datetime(2026, 11, 24, 15, 0, tzinfo=UTC),
        datetime(2026, 11, 26, 13, 0, tzinfo=UTC),
        datetime(2026, 11, 26, 15, 0, tzinfo=UTC),
    ]
    assert all(s.ends_at - s.starts_at == timedelta(hours=2) for s in found)
    # 14 days from Tuesday: Tue/Thu twice each, two slots a day.
    assert len(found) == 8


def test_a_slot_is_taken_when_as_many_setups_start_then_as_fit() -> None:
    now = datetime(2026, 11, 23, 15, 0, tzinfo=UTC)
    rules = SlotRules(days=(1,), opens="08:00", closes="10:00", minutes=120, per_time=2)
    first = slots(now, rules, [])[0].starts_at
    assert slots(now, rules, [first])[0].starts_at == first
    assert slots(now, rules, [first, first])[0].starts_at != first


def test_lead_days_zero_still_never_offers_a_time_already_past() -> None:
    now = datetime(2026, 11, 24, 16, 30, tzinfo=UTC)  # Tuesday 11:30 in New York
    found = slots(now, SlotRules(days=(1,), lead_days=0, minutes=60), [])
    assert found[0].starts_at > now
    assert found[0].starts_at == datetime(2026, 11, 24, 17, 0, tzinfo=UTC)


def test_bad_slot_rules_are_refused() -> None:
    for wrong in (
        SlotRules(days=()),
        SlotRules(opens="12:00", closes="08:00"),
        SlotRules(minutes=5),
        SlotRules(per_time=0),
        SlotRules(lead_days=31),
    ):
        with pytest.raises(ValidationError):
            check_slot_rules(wrong)
    with pytest.raises(ValidationError):
        clean_settings(Settings(patient_steps_off=frozenset({"confirm"})))
    assert clean_settings(Settings(patient_steps_off=frozenset({"payment"})))


def test_progress_is_in_plain_words_from_the_stage() -> None:
    assert progress("read", "running", booked=False) == "received"
    assert progress("documents", "waiting", booked=False) == "waiting_on_doctor"
    assert progress("authorization", "waiting", booked=False) == "checking_insurance"
    assert progress("registration", "waiting", booked=False) == "ready"
    assert progress("schedule", "waiting", booked=True) == "scheduled"
    assert progress("handover", "running", booked=False) == "scheduled"


# ---- the document version and pictures ---------------------------------------------------


def test_the_version_is_a_hash_of_the_exact_text() -> None:
    text = "SAMPLE\nI agree."
    assert version_hash(text) == version_hash("SAMPLE\r\nI agree.")
    assert version_hash(text) != version_hash("SAMPLE\nI agree")
    assert len(version_hash(text)) == 64


def test_the_built_in_documents_are_marked_as_sample_wording() -> None:
    for kind in PAPER_KINDS:
        assert BUILT_IN[kind].startswith(SAMPLE_MARK)
        assert clean_template(kind, "document", BUILT_IN[kind])
    with pytest.raises(ValidationError):
        clean_template("privacy_notice", "document", "Dear {first_name}")


def test_pictures_are_known_by_their_bytes_not_their_name() -> None:
    assert sniff_image(_png()) == "image/png"
    assert sniff_image(_jpeg()) == "image/jpeg"
    assert sniff_image(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"
    assert sniff_image(b"%PDF-1.7 card.jpg") is None
    assert sniff_image(b"GIF89a") is None
    with pytest.raises(ValidationError, match="take the photo again or choose a JPEG or PNG"):
        card_image(b"<html>photo.jpg</html>")
    # A phone's HEIC photo gets the same plain words.
    with pytest.raises(ValidationError, match="take the photo again or choose a JPEG or PNG"):
        card_image(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00")
    with pytest.raises(ValidationError, match="too big"):
        card_image(b"\xff\xd8\xff" + b"0" * (10 * 1024 * 1024))
    with pytest.raises(ValidationError):
        card_image(b"")
    assert drawn_signature(b"") == b""
    with pytest.raises(ValidationError, match="PNG"):
        drawn_signature(_jpeg())
    with pytest.raises(ValidationError):
        typed_name(" x ")


# ---- the patient's steps through the desk -------------------------------------------------


def _desk(world: World) -> PatientDesk:
    return PatientDesk(world.store, world.engine, now=lambda: world.clock, outside=world.outside)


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


async def test_the_page_before_the_date_of_birth_shows_no_clinical_detail() -> None:
    world = World()
    case = await _registered(world)
    page = await _desk(world).page(TENANT, case.id, "register")
    assert page.open and page.progress == "ready"
    assert [step.key for step in page.steps] == ["confirm", "paperwork", "card", "setup", "payment"]
    shown = repr(page).casefold()
    for secret in ("e0601", "sample health", "exampleson", "testa", "1957", "240"):
        assert secret not in shown


async def test_a_wrong_date_of_birth_counts_and_shows_nothing() -> None:
    world = World()
    case = await _registered(world)
    with pytest.raises(PermissionDeniedError):
        await _desk(world).verify(TENANT, case.id, "register", birth_date="01/01/1960")
    assert world.store.guards[(TENANT, case.id)].wrong == 1
    with pytest.raises(NotFoundError):
        await _desk(world).verify(TENANT, case.id, "feedback", birth_date=DOB)


async def test_after_the_date_of_birth_the_details_and_estimate_are_shown() -> None:
    world = World()
    case = await _registered(world)
    _page, journey = await _desk(world).verify(TENANT, case.id, "register", birth_date=DOB)
    assert journey.first_name == "Testa" and journey.codes == ("E0601", "E0562")
    assert journey.insurance == "Sample Health Plan"
    assert journey.estimate is not None and journey.estimate.patient_cents == 24000
    assert journey.estimate.insurance_cents == 96000
    assert [p.kind for p in journey.papers] == list(PAPER_KINDS)
    assert all(p.sample and p.signed_at is None for p in journey.papers)
    assert journey.slots


async def test_a_signature_is_recorded_once_and_never_changed() -> None:
    world = World()
    case = await _registered(world)
    desk = _desk(world)
    _page, journey = await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    paper = journey.papers[0]
    _page, after = await desk.sign(
        TENANT,
        case.id,
        "register",
        birth_date=DOB,
        document=paper.kind,
        name="  Testa   Sampleton ",
        drawing=_png(),
        version=paper.version,
        ip="203.0.113.7",
        user_agent="Synthetic phone browser",
    )
    stored = world.store.signature_rows[0]
    assert stored.name == "Testa Sampleton" and stored.text == paper.text
    assert stored.version_hash == paper.version and stored.template_version == 0
    assert (stored.ip, stored.user_agent) == ("203.0.113.7", "Synthetic phone browser")
    assert stored.signed_at == world.clock and stored.drawing.startswith(b"\x89PNG")
    assert after.papers[0].signed_at == world.clock
    with pytest.raises(ConflictError):
        await desk.sign(
            TENANT,
            case.id,
            "register",
            birth_date=DOB,
            document=paper.kind,
            name="Someone Else",
            drawing=b"",
            version=paper.version,
            ip="",
            user_agent="",
        )
    assert len(world.store.signature_rows) == 1
    # The activity says what was signed, never the name.
    said = " ".join(world.said(case))
    assert "The patient signed the assignment of benefits." in said
    assert "Sampleton" not in said and "203.0.113.7" not in said


async def test_a_new_wording_keeps_the_signed_text_and_a_stale_page_is_refused() -> None:
    world = World()
    case = await _registered(world)
    desk = _desk(world)
    _page, journey = await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    first, second = journey.papers[0], journey.papers[1]
    await desk.sign(
        TENANT,
        case.id,
        "register",
        birth_date=DOB,
        document=first.kind,
        name="Testa Sampleton",
        drawing=b"",
        version=first.version,
        ip="",
        user_agent="",
    )
    await world.messages.save_template(
        TENANT,
        ADMIN,
        "assignment_of_benefits",
        "document",
        "Our own assignment wording for {client_name}.",
    )
    await world.messages.save_template(
        TENANT, ADMIN, "privacy_notice", "document", "Our own privacy notice."
    )
    _page, journey = await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    # The signed one keeps the words that were signed; the unsigned one shows the new words.
    assert journey.papers[0].text == first.text and journey.papers[0].signed_at is not None
    assert journey.papers[1].text == "Our own privacy notice." and not journey.papers[1].sample
    with pytest.raises(ValidationError, match="changed"):
        await desk.sign(
            TENANT,
            case.id,
            "register",
            birth_date=DOB,
            document=second.kind,
            name="Testa Sampleton",
            drawing=b"",
            version=second.version,
            ip="",
            user_agent="",
        )


async def test_the_card_photo_is_kept_and_the_order_checks_its_documents_again() -> None:
    world = World()
    # The CPAP rules now also need an insurance card. The fax has none.
    rules = world.store.rules[RULES_CPAP]
    world.store.rules[RULES_CPAP] = replace(
        rules,
        requirements=(
            *rules.requirements,
            Requirement("document", "insurance", "A copy of the insurance card"),
        ),
    )
    case = await world.one()
    assert case.stage == "documents" and "A copy of the insurance card" in case.missing
    world.later(hours=1)
    desk = _desk(world)
    _page, _journey = await desk.card(
        TENANT, case.id, "register", birth_date=DOB, side="front", data=_jpeg()
    )
    case = world.case(case)
    assert "card:front" in case.marks
    assert any(d.kind == "insurance" and d.pages == () for d in case.documents)
    # The order qualifies now and moves on past the documents stage.
    assert case.stage != "documents"
    key = f"intake/{TENANT}/cases/{case.id}/insurance-card-front"
    assert world.files.data[key].startswith(b"\xff\xd8\xff")
    with pytest.raises(ValidationError):
        await desk.card(
            TENANT, case.id, "register", birth_date=DOB, side="back", data=b"%PDF-1.4 not a photo"
        )
    _page, journey = await desk.card(
        TENANT, case.id, "register", birth_date=DOB, side="back", data=_png()
    )
    assert journey.card == ("front", "back")
    kind, data = await world.desk_steps().card_for(TENANT, case.id, "back")
    assert kind == "image/png" and data.startswith(b"\x89PNG")
    assert "The patient sent a photo of the front of the insurance card." in world.said(case)


async def _scheduled(world: World) -> Case:
    case = await _registered(world)
    case = await world.engine.event(TENANT, case.id, "registered")
    assert (case.stage, case.waiting_for) == ("schedule", "setup")
    return case


async def test_a_requested_time_reaches_scheduling_and_a_person_confirms_it() -> None:
    world = World()
    case = await _scheduled(world)
    desk = _desk(world)
    _page, journey = await desk.verify(TENANT, case.id, "schedule", birth_date=DOB)
    slot = journey.slots[0]
    _page, journey = await desk.setup(
        TENANT,
        case.id,
        "schedule",
        birth_date=DOB,
        kind="home",
        starts_at=slot.starts_at,
        address="12 Example Street, Faketown",
        reminder=True,
    )
    assert journey.appointment is not None and journey.appointment.status == "requested"
    assert slot.starts_at not in {s.starts_at for s in journey.slots}
    case = world.case(case)
    assert (case.state, case.reason) == ("needs_person", "confirm_setup_time")
    item = world.open_item(case)
    assert "home visit on" in item.detail
    await world.engine.resolve(TENANT, item.id, Resolution("confirm_time", {}), by=USER)
    booked = next(iter(world.store.appointment_rows.values()))
    assert booked.status == "confirmed" and booked.decided_by == USER
    assert booked.address == "12 Example Street, Faketown"
    case = world.case(case)
    assert (case.stage, case.waiting_for) == ("schedule", "setup")
    told = world.outbox.all("text")[-1].body
    # The clock moved to Tuesday; the first slot is a day later.
    assert "your setup is booked for Wednesday, November 25, 8:00 AM to 10:00 AM" in told
    page = await desk.page(TENANT, case.id, "schedule")
    assert page.progress == "scheduled"
    with pytest.raises(ConflictError):
        await desk.setup(
            TENANT,
            case.id,
            "schedule",
            birth_date=DOB,
            kind="clinic",
            starts_at=journey.slots[1].starts_at,
            address="",
            reminder=False,
        )


async def test_a_taken_or_made_up_time_is_refused_and_another_time_replaces_a_request() -> None:
    world = World()
    case = await _scheduled(world)
    desk = _desk(world)
    _page, journey = await desk.verify(TENANT, case.id, "schedule", birth_date=DOB)
    with pytest.raises(ValidationError, match="no longer free"):
        await desk.setup(
            TENANT,
            case.id,
            "schedule",
            birth_date=DOB,
            kind="clinic",
            starts_at=NOW + timedelta(minutes=7),
            address="",
            reminder=False,
        )
    first, second = journey.slots[0], journey.slots[1]
    await desk.setup(
        TENANT,
        case.id,
        "schedule",
        birth_date=DOB,
        kind="clinic",
        starts_at=first.starts_at,
        address="",
        reminder=False,
    )
    await desk.setup(
        TENANT,
        case.id,
        "schedule",
        birth_date=DOB,
        kind="clinic",
        starts_at=second.starts_at,
        address="",
        reminder=False,
    )
    rows = sorted(world.store.appointment_rows.values(), key=lambda a: a.requested_at)
    assert [a.status for a in rows] == ["cancelled", "requested"]
    open_items = [
        i for i in world.store.needs.values() if i.case_id == case.id and i.state == "open"
    ]
    assert len(open_items) == 1 and "clinic" in open_items[0].detail
    # A person cannot take it: the patient is called for another time.
    await world.engine.resolve(TENANT, open_items[0].id, Resolution("other_time", {}), by=USER)
    assert rows[1].id in world.store.appointment_rows
    assert world.store.appointment_rows[rows[1].id].status == "cancelled"
    assert (world.case(case).stage, world.case(case).waiting_for) == ("schedule", "setup")


async def test_a_home_visit_needs_an_address() -> None:
    world = World()
    case = await _scheduled(world)
    desk = _desk(world)
    _page, journey = await desk.verify(TENANT, case.id, "schedule", birth_date=DOB)
    with pytest.raises(ValidationError, match="address"):
        await desk.setup(
            TENANT,
            case.id,
            "schedule",
            birth_date=DOB,
            kind="home",
            starts_at=journey.slots[0].starts_at,
            address=" ",
            reminder=False,
        )


async def test_without_a_payment_port_the_office_takes_payment_at_setup() -> None:
    world = World()
    case = await _registered(world)
    desk = _desk(world)
    _page, journey = await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    assert not journey.payment.available and journey.payment.status == "none"
    assert next(s for s in journey.steps if s.key == "payment").state == "info"
    with pytest.raises(ValidationError, match="take payment at setup"):
        await desk.pay(TENANT, case.id, "register", birth_date=DOB)


async def test_with_a_payment_port_the_patient_pays_on_the_providers_page() -> None:
    world = World()
    world.outside = replace(world.outside, payments=SimplePayments())
    case = await _registered(world)
    desk = _desk(world)
    _page, journey = await desk.pay(TENANT, case.id, "register", birth_date=DOB)
    assert journey.payment.status == "paid" and journey.payment.amount_cents == 24000
    assert next(s for s in journey.steps if s.key == "payment").state == "done"
    assert "The patient paid on the payment page." in world.said(case)
    # Paying again makes no second session.
    await desk.pay(TENANT, case.id, "register", birth_date=DOB)
    assert world.outside.payments is not None
    assert len(world.outside.payments.made) == 1  # pyright: ignore[reportAttributeAccessIssue]


async def test_a_pending_payment_keeps_its_link_and_a_skipped_step_is_gone() -> None:
    world = World()
    world.outside = replace(world.outside, payments=SimplePayments(pays=False))
    case = await _registered(world)
    desk = _desk(world)
    _page, journey = await desk.pay(TENANT, case.id, "register", birth_date=DOB)
    assert journey.payment.status == "pending" and journey.payment.url.startswith("https://")
    world.set_settings(patient_steps_off=frozenset({"payment", "card"}))
    page = await desk.page(TENANT, case.id, "register")
    assert [step.key for step in page.steps] == ["confirm", "paperwork", "setup"]
    with pytest.raises(NotFoundError):
        await desk.card(TENANT, case.id, "register", birth_date=DOB, side="front", data=_jpeg())


async def test_a_signed_record_downloads_as_a_pdf_for_staff() -> None:
    world = World()
    case = await _registered(world)
    desk = _desk(world)
    _page, journey = await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    paper = journey.papers[2]
    await desk.sign(
        TENANT,
        case.id,
        "register",
        birth_date=DOB,
        document=paper.kind,
        name="Testa Sampleton",
        drawing=_png((300, 80)),
        version=paper.version,
        ip="198.51.100.2",
        user_agent="Synthetic",
    )
    name, data = await world.desk_steps().signed_record(TENANT, case.id, paper.kind)
    assert name.endswith("-financial-responsibility-signed.pdf")
    assert data.startswith(b"%PDF")
    with pytest.raises(NotFoundError):
        await world.desk_steps().signed_record(TENANT, case.id, "privacy_notice")
    staff = await world.desk_steps().for_staff(TENANT, case.id)
    assert [p.signed_at is not None for p in staff.papers] == [False, False, True]


async def test_the_setup_booked_message_is_held_in_shadow() -> None:
    world = World()
    case = await _scheduled(world)
    desk = _desk(world)
    _page, journey = await desk.verify(TENANT, case.id, "schedule", birth_date=DOB)
    await desk.setup(
        TENANT,
        case.id,
        "schedule",
        birth_date=DOB,
        kind="clinic",
        starts_at=journey.slots[0].starts_at,
        address="",
        reminder=False,
    )
    sent_before = len(world.outbox.all("text"))
    world.set_settings(
        autonomy={**world.store.agents[TENANT].settings.autonomy, "scheduling_assistant": "shadow"}
    )
    item = world.open_item(world.case(case))
    await world.engine.resolve(TENANT, item.id, Resolution("confirm_time", {}), by=USER)
    assert len(world.outbox.all("text")) == sent_before
    held = [m for m in world.store.message_rows.values() if m.kind == "setup_confirmed"]
    assert held and all(m.status == "held" for m in held)
