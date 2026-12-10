"""The place on the page a value came from, pages classified by hand, and two fixes: blank
contact fields never wipe consent, and a doctor's reply closes a stale item."""

from __future__ import annotations

import pytest

from connect.modules.intake.domain.case import Case, PageClass, Resolution
from connect.modules.intake.domain.extraction import Box, Line, Page
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.domain.orders import Document
from connect.modules.intake.domain.review import find_place, relabel
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, World
from connect.platform.common.errors import ValidationError

FIRST_PAGE = CPAP_FAX.split("\f")[0]
REPLY = (
    "SLEEP STUDY\nPatient: Testa Sampleton\nDOB: 03/04/1957\n"
    "Member ID: ZZT0001234\nAHI: 22\nHCPCS: E0601, E0562\n"
)


def _line(text: str, top: float) -> Line:
    return Line(text, Box(0.1, top, 0.9, top + 0.05))


PAGES = (
    Page(1, (_line("DME ORDER FORM", 0.1), _line("DOB: 03/04/1957", 0.2))),
    Page(2, (_line("SLEEP STUDY", 0.1), _line("AHI: 22 events", 0.3), _line("per hour", 0.35))),
)


def test_a_quote_is_found_on_its_page_with_its_box() -> None:
    assert find_place(PAGES, "DOB: 03/04/1957", 1) == (1, Box(0.1, 0.2, 0.9, 0.25))


def test_a_quote_over_two_lines_gets_one_box_around_both() -> None:
    page, box = find_place(PAGES, "AHI: 22 events per hour", 2) or (0, None)
    assert box is not None
    assert (page, box.top, box.bottom) == (2, pytest.approx(0.3), pytest.approx(0.4))


def test_a_quote_is_looked_for_on_the_other_pages_when_not_on_its_own() -> None:
    page, box = find_place(PAGES, "SLEEP STUDY", 1) or (0, None)
    assert box is not None
    assert (page, box.top, box.bottom) == (2, pytest.approx(0.1), pytest.approx(0.15))


def test_no_quote_or_words_not_on_any_page_have_no_place() -> None:
    assert find_place(PAGES, "", 1) is None
    assert find_place(PAGES, "Epworth 12", 2) is None


def test_relabelling_a_page_regroups_the_documents() -> None:
    documents = (Document("prescription", (1,)), Document("other", (2, 3)))
    assert relabel(documents, 2, "prescription") == (
        Document("prescription", (1, 2)),
        Document("other", (3,)),
    )
    assert relabel(documents, 3, "study") == (
        Document("prescription", (1,)),
        Document("other", (2,)),
        Document("study", (3,)),
    )
    with pytest.raises(ValidationError, match="not part of this order"):
        relabel(documents, 9, "study")


async def test_each_value_gets_its_place_on_the_page() -> None:
    world = World()
    case = await world.one()
    places = await world.desk.places(TENANT, case.id)
    by_index = {place.index: place for place in places}
    dob = next(i for i, value in enumerate(case.values) if value.name == "patient_dob")
    assert by_index[dob].page == 1
    assert by_index[dob].box is not None
    ahi = next(i for i, value in enumerate(case.values) if value.name == "finding:ahi")
    assert by_index[ahi].page == 2


async def test_a_page_classified_by_hand_makes_the_order_check_its_documents_again() -> None:
    world = World()
    case = await world.one()
    assert case.stage == "authorization"
    case = await world.engine.reclassify(TENANT, case.id, 2, "chart_notes", by=USER)
    assert case.documents == (Document("prescription", (1,)), Document("chart_notes", (2,)))
    assert [(item.page, item.kind, item.by) for item in case.classified] == [
        (2, "chart_notes", USER)
    ]
    # The study is gone, so the order goes back and the doctor is asked for it.
    assert (case.stage, case.waiting_for) == ("documents", "doctor")
    assert "The sleep study" in case.missing
    assert "A person classified page 2 as chart notes." in world.said(case)

    # Classified back as the study: the order qualifies and moves on again.
    case = await world.engine.reclassify(TENANT, case.id, 2, "study", by=USER)
    assert case.stage not in ("qualify", "documents")
    qualified = case.step("qualify")
    assert qualified is not None and qualified.level == "high"
    assert [(item.page, item.kind) for item in case.classified] == [(2, "study")]


async def test_a_page_type_must_come_from_the_list_and_the_page_from_the_order() -> None:
    world = World()
    case = await world.one()
    with pytest.raises(ValidationError, match="from the list"):
        await world.engine.reclassify(TENANT, case.id, 2, "pizza", by=USER)
    with pytest.raises(ValidationError, match="not part of this order"):
        await world.engine.reclassify(TENANT, case.id, 7, "study", by=USER)


async def test_the_sorter_keeps_a_page_a_person_classified() -> None:
    world = World()
    fax = await world.engine.receive(
        TENANT, data=CPAP_FAX.encode(), content_type="text/plain", source="upload", sender="test"
    )
    kept = PageClass(2, "chart_notes", USER, NOW)
    cases = await world.engine.sort(TENANT, fax.id, classified=[kept])
    assert len(cases) == 1
    assert cases[0].documents == (
        Document("prescription", (1,)),
        Document("chart_notes", (2,)),
    )
    assert cases[0].classified == (kept,)


# ---- fixes found in batch 1 -------------------------------------------------------------


async def _not_responding(world: World) -> Case:
    case = await world.one()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.reason == "patient_not_responding"
    return case


async def test_blank_contact_fields_never_wipe_the_recorded_consent() -> None:
    world = World()
    case = await _not_responding(world)
    patient_id = case.patient_id
    assert patient_id is not None
    recorded = Consent(text=True, email=True, phone="5550100142", email_address="t@example.test")
    await world.patients.save_consent(TENANT, patient_id, recorded)
    item = world.open_item(case)
    await world.engine.resolve(
        TENANT, item.id, Resolution("retry", {"phone": " ", "email": ""}), by=USER
    )
    assert await world.patients.consent(TENANT, patient_id) == recorded


async def test_a_new_number_keeps_the_email_already_recorded() -> None:
    world = World()
    case = await _not_responding(world)
    patient_id = case.patient_id
    assert patient_id is not None
    await world.patients.save_consent(
        TENANT, patient_id, Consent(email=True, email_address="t@example.test")
    )
    item = world.open_item(case)
    await world.engine.resolve(
        TENANT, item.id, Resolution("retry", {"phone": "(555) 010-0142"}), by=USER
    )
    assert await world.patients.consent(TENANT, patient_id) == Consent(
        text=True, email=True, phone="5550100142", email_address="t@example.test"
    )


async def test_a_reply_from_the_doctor_closes_the_doctor_not_responding_item() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    for _ in range(3):
        world.later(days=4)
        await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.reason == "doctor_not_responding"
    item = world.open_item(case)

    await world.one(REPLY)
    resumed = world.case(case)
    assert resumed.stage == "authorization"
    assert world.store.needs[item.id].state == "withdrawn"
    assert 'Closed "Doctor not responding": the doctor\'s office sent documents.' in world.said(
        case
    )


async def test_a_reply_still_missing_something_asks_the_doctor_again() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    assert len(world.outbox.all("fax")) == 1
    await world.one(REPLY.replace("AHI: 22\n", ""))
    case = world.case(case)
    assert (case.stage, case.waiting_for) == ("documents", "doctor")
    assert case.missing == ("AHI",)
    faxes = world.outbox.all("fax")
    assert len(faxes) == 2
    assert "AHI" in faxes[-1].body and "The sleep study" not in faxes[-1].body
