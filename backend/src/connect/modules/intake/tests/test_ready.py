"""Client wireframes W12 to W14: "Confirm your info" with corrections for a person, the time
per step, rental month 1 on the estimate, the case header with the acknowledgement text,
"Save draft", the clean order check, "Send reminder now", "Opened", the message preview and
the review link. All data is invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest

from connect.modules.intake.api.routes import IntakeMessageModel
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.patient import PatientDesk, clean_corrections
from connect.modules.intake.application.ready import LINK_SHOWN, ReadyDesk
from connect.modules.intake.domain.case import Case, Resolution, RuleCheck
from connect.modules.intake.domain.drafts import draft_json, draft_of
from connect.modules.intake.domain.messages import Consent, SentMessage, patient_message
from connect.modules.intake.domain.order_checks import (
    ChecksRun,
    RxItem,
    RxResult,
    SameSimilarResult,
)
from connect.modules.intake.domain.ready import (
    OPENED,
    ack_status,
    clean_order,
    minutes_words,
    opened_ids,
    sender_number,
    step_minutes,
)
from connect.modules.intake.domain.rules import Coverage
from connect.modules.intake.domain.templates import allowed_fields, clean_template
from connect.modules.intake.domain.workflow import Settings, clean_settings
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, World
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

CONSENT = Consent(text=True, phone="5550100142")
DOB = "03/04/1957"
ADMIN = Actor(USER, administrator=True)
OTHER = UUID("44444444-4444-4444-8444-444444444444")


def _desk(world: World) -> PatientDesk:
    return PatientDesk(world.store, world.engine, now=lambda: world.clock, outside=world.outside)


def _ready(world: World) -> ReadyDesk:
    return ReadyDesk(world.store, world.engine, now=lambda: world.clock)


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


def _patient_rows(world: World, case: Case) -> list[SentMessage]:
    return sorted(
        (
            m
            for m in world.store.message_rows.values()
            if m.case_id == case.id and m.audience == "patient"
        ),
        key=lambda m: m.created_at,
    )


# ---- W12: confirm your info, time per step, rental month 1 ------------------------------


async def test_confirm_your_info_shows_name_address_and_masked_insurance() -> None:
    world = World()
    case = await _registered(world)
    _page, journey = await _desk(world).verify(TENANT, case.id, "register", birth_date=DOB)
    assert journey.full_name.startswith("Testa")
    assert journey.home_address
    assert journey.insurance == "Sample Health Plan"
    member = case.value("member_id")
    assert member and member not in journey.member_id
    assert journey.member_id == f"ending in {member[-4:]}"


async def test_corrections_go_to_a_person_and_never_change_the_record() -> None:
    world = World()
    case = await _registered(world)
    before = world.case(case).values
    await _desk(world).register(
        TENANT,
        case.id,
        birth_date=DOB,
        phone="5550100142",
        email="",
        consent_text=True,
        consent_email=False,
        corrections={"name": "  Testa   Q. Sampleton ", "insurance": "New plan since May"},
    )
    after = world.case(case)
    assert after.values == before
    notes = [n for n in world.store.note_rows.values() if n.case_id == case.id]
    assert len(notes) == 1 and notes[0].state == "open"
    assert "Name: Testa Q. Sampleton" in notes[0].text
    assert "Insurance: New plan since May" in notes[0].text
    assert "Address" not in notes[0].text
    said = " ".join(world.said(case))
    assert "asked to correct their name, insurance" in said
    # The activity is not sealed: it never carries the patient's words.
    assert "Sampleton" not in said and "May" not in said


async def test_nothing_corrected_makes_no_note() -> None:
    world = World()
    case = await _registered(world)
    await _desk(world).register(
        TENANT,
        case.id,
        birth_date=DOB,
        phone="5550100142",
        email="",
        consent_text=True,
        consent_email=False,
        corrections={"name": " ", "other": "ignored"},
    )
    assert not [n for n in world.store.note_rows.values() if n.case_id == case.id]
    assert clean_corrections({"address": "1 Sample St", "x": "y"}) == (("address", "1 Sample St"),)


async def test_corrections_after_signing_say_the_signed_documents_stay() -> None:
    world = World()
    case = await _registered(world)
    desk = _desk(world)
    _page, journey = await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    paper = journey.papers[0]
    await desk.sign(
        TENANT,
        case.id,
        "register",
        birth_date=DOB,
        document=paper.kind,
        name="Testa Sampleton",
        drawing=b"",
        version=paper.version,
        ip="",
        user_agent="",
    )
    await desk.register(
        TENANT,
        case.id,
        birth_date=DOB,
        phone="",
        email="",
        consent_text=False,
        consent_email=False,
        corrections={"address": "2 Example Road"},
    )
    note = next(n for n in world.store.note_rows.values() if n.case_id == case.id)
    assert "They stay as signed." in note.text
    assert world.store.signature_rows[0].name == "Testa Sampleton"


async def test_each_step_has_a_time_and_the_total_counts_the_steps_left() -> None:
    world = World()
    case = await _registered(world)
    _page, journey = await _desk(world).verify(TENANT, case.id, "register", birth_date=DOB)
    minutes = {step.key: (step.state, step.minutes) for step in journey.steps}
    # Three documents to sign, a minute each. No payment provider: nothing to do there.
    assert minutes == {
        "confirm": ("todo", 1),
        "paperwork": ("todo", 3),
        "card": ("todo", 1),
        "setup": ("todo", 1),
        "payment": ("info", 0),
    }
    assert journey.minutes == 6 and journey.minutes_words == "About 6 minutes"
    world.set_settings(patient_steps_off=frozenset({"card", "setup", "payment"}))
    _page, fewer = await _desk(world).verify(TENANT, case.id, "register", birth_date=DOB)
    assert fewer.minutes == 4
    assert step_minutes("paperwork", "todo", 2) == 2
    assert minutes_words(1) == "About 1 minute" and minutes_words(0) == ""


async def test_reply_by_text_only_with_texting_and_consent() -> None:
    world = World()
    case = await _registered(world)
    _page, journey = await _desk(world).verify(TENANT, case.id, "register", birth_date=DOB)
    assert journey.reply_by_text
    assert case.patient_id is not None
    await world.patients.save_consent(
        TENANT, case.patient_id, Consent(email=True, email_address="t@example.test")
    )
    _page, journey = await _desk(world).verify(TENANT, case.id, "register", birth_date=DOB)
    assert not journey.reply_by_text


async def test_a_rental_line_says_month_1_with_the_first_months_share() -> None:
    world = World()
    case = await _registered(world)
    assert case.order_id is not None
    order = await world.store.get_order(TENANT, case.order_id)
    assert order is not None
    items = tuple(
        replace(item, price_type="RENT") if item.hcpcs == "E0601" else item for item in order.items
    )
    await world.store.save_order(replace(order, items=items))
    _page, journey = await _desk(world).verify(TENANT, case.id, "register", birth_date=DOB)
    estimate = journey.estimate
    assert estimate is not None
    rental = next(line for line in estimate.lines if line.rental)
    assert rental.label.startswith("E0601") and rental.label.endswith("rental, month 1 of 13")
    total = sum(line.cents for line in estimate.lines)
    assert rental.patient_cents == round(estimate.patient_cents * rental.cents / total)
    other = next(line for line in estimate.lines if not line.rental)
    assert other.patient_cents is None and "month" not in other.label
    # The total, the cap note and the basis are as before.
    assert estimate.patient_cents == 24000 and estimate.insurance_cents == 96000


# ---- W13: the case header, Save draft ---------------------------------------------------


async def test_the_header_has_the_fax_number_pages_time_and_the_ack_text() -> None:
    world = World()
    fax = await world.engine.receive(
        TENANT,
        data=CPAP_FAX.encode(),
        content_type="text/plain",
        source="email",
        sender="5550100199 (fax@example.test)",
    )
    cases = await world.engine.sort(TENANT, fax.id)
    case = await world.engine.advance(TENANT, cases[0].id)
    header = await _ready(world).header(TENANT, case.id)
    assert header.fax_number == "5550100199"
    assert header.sender == "5550100199 (fax@example.test)"
    stored = world.store.faxes[fax.id]
    assert header.page_count == stored.page_count == 2
    assert header.received_at == fax.received_at
    # No consent on file: the acknowledgement did not go, and the header says why.
    assert header.ack.state == "not_sent"
    assert header.ack.words == "Not sent: no consent on file"


def _message(status: str, **changes: object) -> SentMessage:
    base = SentMessage(
        id=UUID(int=7),
        tenant_id=TENANT,
        case_id=UUID(int=8),
        audience="patient",
        channel="text",
        kind="order_received",
        status="sent",
        created_at=NOW,
    )
    return replace(base, status=status, **changes)  # pyright: ignore[reportArgumentType]


def test_the_ack_text_says_sent_or_why_not() -> None:
    sent = _message("delivered", sent_at=NOW)
    assert ack_status([sent], turned_on=True) == ack_status([sent], turned_on=True)
    found = ack_status([sent], turned_on=True)
    assert (found.state, found.words, found.at) == ("sent", "Sent", NOW)
    assert ack_status([sent], turned_on=True, opened=frozenset({sent.id})).opened
    later = NOW + timedelta(hours=9)
    waiting = ack_status([_message("scheduled", send_at=later)], turned_on=True)
    assert (waiting.state, waiting.at) == ("waiting", later)
    assert "outside the contact hours" in waiting.words
    assert ack_status([], turned_on=True).words == "Not sent yet"
    assert ack_status([], turned_on=False).state == "off"
    assert ack_status([_message("held")], turned_on=True).words == "Not sent: held by Shadow"
    blocked = ack_status([_message("blocked", problem="do not contact")], turned_on=True)
    assert blocked.words == "Not sent: do not contact"
    # A message that went wins over a later one that did not.
    older = replace(sent, created_at=NOW - timedelta(hours=1))
    assert ack_status([older, _message("failed")], turned_on=True).state == "sent"
    assert sender_number("Fax from (555) 010-0199") == ""
    assert sender_number("5550100199 (fax@example.test)") == "5550100199"
    assert sender_number("fax@example.test") == ""


async def _confirming(world: World) -> Case:
    class OffByOne:
        def propose(self, **kwargs: object):  # type: ignore[no-untyped-def]
            values = world.outside.first.propose(**kwargs)  # pyright: ignore
            return [
                replace(v, value="1957-03-05", quote="Order date: 11/02/2026")
                if v.name == "patient_dob"
                else v
                for v in values
            ]

    world.engine._outside = replace(world.outside, second=OffByOne())  # pyright: ignore
    case = await world.one()
    assert (case.stage, case.reason) == ("read", "confirm_field")
    return case


async def test_save_draft_keeps_the_fields_without_moving_the_order() -> None:
    world = World()
    case = await _confirming(world)
    item = world.open_item(case)
    ready = _ready(world)
    saved = await ready.save_draft(TENANT, ADMIN, case.id, item.id, {"patient_dob": " 03/04/1957 "})
    assert saved is not None and saved.values == (("patient_dob", "03/04/1957"),)
    after = world.case(case)
    assert (after.stage, after.reason, after.updated_at) == (
        "read",
        "confirm_field",
        case.updated_at,
    )
    assert world.open_item(after).id == item.id
    restored = await ready.draft(TENANT, case.id, item.id)
    assert restored is not None and dict(restored.values) == {"patient_dob": "03/04/1957"}
    assert await ready.draft(TENANT, case.id, OTHER) is None
    assert draft_of(draft_json(restored)) == restored
    with pytest.raises(ValidationError):
        await ready.save_draft(TENANT, ADMIN, case.id, item.id, {"member_id": "X"})
    with pytest.raises(NotFoundError):
        await ready.save_draft(TENANT, ADMIN, OTHER, item.id, {})
    # Nothing typed clears it.
    assert await ready.save_draft(TENANT, ADMIN, case.id, item.id, {"patient_dob": ""}) is None
    assert await ready.draft(TENANT, case.id, item.id) is None
    # A settled item takes no draft.
    await world.engine.resolve(
        TENANT, item.id, Resolution("values", {"patient_dob": "03/04/1957"}), by=USER
    )
    with pytest.raises(ConflictError):
        await ready.save_draft(TENANT, ADMIN, case.id, item.id, {"patient_dob": "03/04/1957"})


# ---- W14: the clean order check ---------------------------------------------------------


async def test_the_clean_order_check_reads_each_state_from_the_order() -> None:
    world = World()
    case = await world.one()
    assert case.order_id is not None
    order = await world.store.get_order(TENANT, case.order_id)
    assert order is not None
    bare = replace(case, checks=(), checks_run=None, coverage=None, same_similar_check=None)
    bare_order = replace(
        order,
        same_similar="",
        items=tuple(replace(i, authorization_required=None) for i in order.items),
    )
    lines = {line.key: (line.state, line.words) for line in clean_order(bare, bare_order)}
    assert lines == {
        "documents": ("open", "Not checked yet"),
        "rules": ("open", "Not checked yet"),
        "rx": ("open", "Not checked yet"),
        "same_similar": ("open", "Not checked yet"),
        "eligibility": ("open", "Not checked yet"),
        "prior_auth": ("open", "Not in the fee schedule"),
    }
    done = replace(
        bare,
        checks=(
            RuleCheck("document", "prescription", "Prescription", ("E0601",), True),
            RuleCheck("field", "ahi", "AHI", ("E0601",), True, "pass"),
        ),
        coverage=Coverage(payer_id="SAMPLE", active=True, covered=True),
        same_similar_check=SameSimilarResult(False, "", "Simulator", NOW, ("E0601",), 5),
    )
    run = ChecksRun(
        at=NOW,
        order_type="new_setup",
        payer_id="SAMPLE",
        payer_name="Sample",
        codes=("E0601",),
        rules=(),
        rx=RxResult((RxItem("signature", "ok", ""),)),
    )
    done = replace(done, checks_run=run)
    not_needed = replace(
        order, items=tuple(replace(i, authorization_required=False) for i in order.items)
    )
    lines = {line.key: (line.state, line.words) for line in clean_order(done, not_needed)}
    assert lines == {
        "documents": ("ok", "Complete"),
        "rules": ("ok", "Pass"),
        "rx": ("ok", "Valid"),
        "same_similar": ("ok", "Clear"),
        "eligibility": ("ok", "Active"),
        "prior_auth": ("ok", "Not required"),
    }
    # A person's mark wins, and problems say what they are.
    failed = replace(
        done,
        checks=(
            RuleCheck("document", "prescription", "Prescription", ("E0601",), False),
            RuleCheck("field", "ahi", "AHI", ("E0601",), True, "needs_review"),
        ),
        checks_run=replace(run, rx=RxResult((RxItem("signature", "missing", "No signature"),))),
        coverage=Coverage(payer_id="SAMPLE", active=False, covered=None),
        same_similar_check=SameSimilarResult(True, "", "Simulator", NOW, ("E0601",), 5),
    )
    needed = replace(
        order,
        authorization_number="",
        items=tuple(replace(i, authorization_required=True) for i in order.items),
    )
    lines = {line.key: (line.state, line.words) for line in clean_order(failed, needed)}
    assert lines["documents"] == ("problem", "1 missing")
    assert lines["rules"] == ("open", "Needs review")
    assert lines["rx"][0] == "problem"
    assert lines["same_similar"] == ("problem", "Similar item found")
    assert lines["eligibility"] == ("problem", "Not active")
    assert lines["prior_auth"] == ("open", "Required, not approved yet")
    approved = replace(needed, authorization_number="A-1")
    assert clean_order(failed, approved)[-1].words == "Approved"
    for line in clean_order(failed, needed):
        assert "%" not in line.words


# ---- W14: Send reminder now -------------------------------------------------------------


async def test_send_reminder_now_respects_the_window_consent_and_hours() -> None:
    world = World()
    case = await _registered(world)
    steps = world.desk_steps()
    # The registration link just went: too soon.
    with pytest.raises(ConflictError):
        await steps.remind_now(TENANT, case.id, by=USER)
    world.later(hours=25)
    before = len(world.outbox.all("text"))
    await steps.remind_now(TENANT, case.id, by=USER)
    texts = world.outbox.all("text")
    assert len(texts) == before + 1 and texts[-1].body.startswith("Reminder: ")
    row = _patient_rows(world, case)[-1]
    assert (row.kind, row.status, row.scheduled_by) == ("registration_link", "delivered", USER)
    assert row.attempt >= 1
    # Never twice in a short time.
    world.later(hours=2)
    with pytest.raises(ConflictError):
        await steps.remind_now(TENANT, case.id, by=USER)
    # The gap is a setting.
    world.set_settings(reminder_gap_hours=1)
    world.later(hours=11)  # 01:00 in New York: outside the contact hours.
    await steps.remind_now(TENANT, case.id, by=USER)
    assert _patient_rows(world, case)[-1].status == "scheduled"
    assert len(world.outbox.all("text")) == before + 1


async def test_send_reminder_now_needs_consent_and_steps_left() -> None:
    world = World()
    case = await _registered(world)
    assert case.patient_id is not None
    await world.patients.save_consent(TENANT, case.patient_id, Consent())
    world.later(hours=25)
    with pytest.raises(ValidationError):
        await world.desk_steps().remind_now(TENANT, case.id, by=USER)
    world.set_settings(patient_steps_off=frozenset({"paperwork", "card", "setup", "payment"}))
    world.store.cases[case.id] = replace(
        world.case(case), marks=world.case(case).marks | {"registered"}
    )
    with pytest.raises(ValidationError, match="no step left"):
        await world.desk_steps().remind_now(TENANT, case.id, by=USER)


def test_the_reminder_gap_and_review_link_are_checked_settings() -> None:
    assert Settings().reminder_gap_hours == 24 and Settings().review_url == ""
    for wrong in (
        Settings(reminder_gap_hours=0),
        Settings(reminder_gap_hours=169),
        Settings(review_url="http://reviews.example.test"),
        Settings(review_url="https://reviews.example.test/a b"),
    ):
        with pytest.raises(ValidationError):
            clean_settings(wrong)
    assert clean_settings(Settings(review_url="https://reviews.example.test/sample"))


# ---- W14: Opened, the message preview, the review link ----------------------------------


async def test_opening_the_link_marks_its_message_opened_once() -> None:
    world = World()
    case = await _registered(world)
    link_row = next(m for m in _patient_rows(world, case) if m.kind == "registration_link")
    assert await _ready(world).opened(TENANT, case.id) == frozenset()
    # Seeing the page before the date of birth (a link preview) does not count.
    await _desk(world).page(TENANT, case.id, "register")
    assert await _ready(world).opened(TENANT, case.id) == frozenset()
    await _desk(world).verify(TENANT, case.id, "register", birth_date=DOB)
    await _desk(world).verify(TENANT, case.id, "register", birth_date=DOB)
    assert await _ready(world).opened(TENANT, case.id) == frozenset({link_row.id})
    assert f"{OPENED}{link_row.id}" in world.case(case).marks
    said = world.said(case)
    assert said.count("The patient opened the link from our message.") == 1
    shown = IntakeMessageModel.of(link_row, True)
    assert (shown.status_label, shown.opened) == ("Opened", True)
    assert IntakeMessageModel.of(link_row).status_label != "Opened"
    assert opened_ids({"opened:not-a-uuid", "registered"}) == frozenset()


async def test_the_preview_fills_the_fields_and_counts_the_segments() -> None:
    world = World()
    case = await _registered(world)
    rows = len(_patient_rows(world, case))
    found = await _ready(world).preview(TENANT, case.id, "registration_link", "text")
    assert LINK_SHOWN in found.body and "https://" not in found.body
    assert found.stop_line and found.segments >= 1 and found.characters > len(found.body) - 20
    assert dict(found.fields)["first_name"] == "Testa"
    for detail in ("E0601", "Sample Health", "Exampleson"):
        assert detail not in found.body
    email = await _ready(world).preview(TENANT, case.id, "registration_link", "email")
    assert email.segments == 0
    with pytest.raises(ValidationError):
        await _ready(world).preview(TENANT, case.id, "doctor_request", "text")
    # Nothing was sent or kept.
    assert len(_patient_rows(world, case)) == rows


def test_the_review_link_goes_only_in_the_follow_up_and_only_when_set() -> None:
    url = "https://reviews.example.test/sample"
    plain = patient_message("follow_up", "", practice="Sample", callback_phone="", link="L")
    assert "review" not in plain
    asked = patient_message(
        "follow_up", "", practice="Sample", callback_phone="", link="L", review_link=url
    )
    assert url in asked and asked.endswith("Reply STOP to stop these messages.")
    other = patient_message(
        "registration_link", "", practice="Sample", callback_phone="", link="L", review_link=url
    )
    assert url not in other
    own = clean_template(
        "follow_up", "text", "Thanks! Review us at {review_link}. Reply STOP to stop."
    )
    mine = patient_message(
        "follow_up", own, practice="Sample", callback_phone="", link="L", review_link=url
    )
    assert mine.count(url) == 1
    assert "review_link" in allowed_fields("follow_up")
    assert "review_link" not in allowed_fields("registration_link")
    with pytest.raises(ValidationError):
        clean_template("order_received", "text", "Review {review_link} Reply STOP")


async def test_the_follow_up_carries_the_review_link_when_the_client_set_one() -> None:
    world = World()
    case = await _registered(world)
    world.set_settings(review_url="https://reviews.example.test/sample")
    await world.messages.send(TENANT, ADMIN, case.id, kind="follow_up", channel="text", when=None)
    assert "https://reviews.example.test/sample" in world.outbox.all("text")[-1].body


async def test_without_a_review_link_the_follow_up_is_unchanged() -> None:
    world = World()
    case = await _registered(world)
    await world.messages.send(TENANT, ADMIN, case.id, kind="follow_up", channel="text", when=None)
    assert "review" not in world.outbox.all("text")[-1].body
