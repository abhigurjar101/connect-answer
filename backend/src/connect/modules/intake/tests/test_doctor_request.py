"""The request to the doctor: a reason per document, the prefilled written order, the CMN
page, the cover sheet and barcode, the person's edits, sending through the gates once, and
the outbox."""

from __future__ import annotations

import io
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pypdfium2 as pdfium  # pyright: ignore[reportMissingTypeStubs]
import pytest

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.doctor_requests import RequestDesk
from connect.modules.intake.application.request_forms import needs_written_order
from connect.modules.intake.domain.barcode import code128, decode128
from connect.modules.intake.domain.case import RuleCheck
from connect.modules.intake.domain.doctor_request import (
    AddedLine,
    OutboxFilter,
    OutboxRow,
    RequestEdits,
    RequestLine,
    edits_json,
    edits_of,
    filter_outbox,
    lines_to_send,
    request_lines,
)
from connect.modules.intake.domain.forms import (
    cmn_page,
    order_status_form,
    proven_values,
    with_pages,
    written_order,
)
from connect.modules.intake.domain.rules import (
    AppliedTree,
    Criterion,
    Requirement,
    ResultNode,
    RuleSet,
    rule_body,
    tree_of,
    validate_requirements,
)
from connect.modules.intake.infrastructure.form_pdf import PillowFormPrinter
from connect.modules.intake.tests.fakes import CPAP_FAX, RULES_CPAP, TENANT, USER, World
from connect.platform.common.errors import ValidationError

FIRST_PAGE = CPAP_FAX.split("\f")[0]


def _check(kind: str, key: str, label: str, result: str = "fail", counts: bool = True):  # type: ignore[no-untyped-def]
    return RuleCheck(kind, key, label, ("E0601",), result == "pass", result, "", counts)  # type: ignore[arg-type]


# ---- a reason per requirement kind ----------------------------------------------------


def test_each_kind_of_requirement_gets_a_plain_reason_and_what_would_satisfy_it() -> None:
    checks = [
        _check("document", "chart_notes", ""),
        _check("field", "length_of_need", "Length of need"),
        _check("finding", "neck_size", "Neck size"),
        _check("question", "f2f", "Does a face-to-face note document the need for home oxygen"),
        _check("signed_within_days", "signature", ""),
        _check("finding", "spo2", "SpO2", result="needs_review"),
    ]
    requirements = {
        "finding:neck_size": Requirement(
            "finding", "neck_size", "Neck size", criterion=Criterion("number", "at_least", 17)
        ),
        "signed_within_days:signature": Requirement("signed_within_days", "signature", "", 183),
    }
    lines = {line.key: line for line in request_lines(checks, (), requirements)}
    document = lines["document:chart_notes"]
    assert document.what == "Chart notes"
    assert document.why.startswith("The coverage rules for E0601 ask for chart notes.")
    assert "recent visit" in document.satisfies
    assert "how long the patient needs" in lines["field:length_of_need"].why
    assert "99 means for life" in lines["field:length_of_need"].satisfies
    assert "neck size be at least 17" in lines["finding:neck_size"].why
    question = lines["question:f2f"]
    assert question.what.endswith("oxygen?")
    assert "do not show that the answer is yes" in question.why
    assert "183 days before the order date" in lines["signed_within_days:signature"].why
    # A check that needs review is for a person, not the doctor.
    assert "finding:spo2" not in lines


def test_an_any_block_met_by_none_is_one_line_naming_each_choice() -> None:
    checks = [
        _check("document", "study", "The sleep study"),
        _check("finding", "ahi", "AHI"),
        _check("document", "chart_notes", "Chart notes"),
    ]
    tree = AppliedTree(
        "E0601",
        RULES_CPAP,
        1,
        "client",
        "CPAP",
        "",
        ResultNode(
            "fail",
            "all",
            children=(
                ResultNode("fail", requirement="document:chart_notes", label="Chart notes"),
                ResultNode(
                    "fail",
                    "any",
                    "",
                    children=(
                        ResultNode("fail", requirement="document:study", label="The sleep study"),
                        ResultNode("fail", requirement="finding:ahi", label="AHI"),
                    ),
                ),
            ),
        ),
    )
    lines = request_lines(checks, (tree,))
    assert [line.key for line in lines] == [
        "document:chart_notes",
        "any:document:study|finding:ahi",
    ]
    choice = lines[1]
    assert choice.what == "One of these documents"
    assert "accept any one of these" in choice.why
    assert choice.satisfies == "Any one of: the sleep study; or AHI."


def test_a_requirement_in_a_labelled_block_names_the_block_and_a_met_block_asks_nothing() -> None:
    checks = [_check("document", "study", "The sleep study"), _check("finding", "ahi", "AHI")]
    labelled = ResultNode(
        "fail",
        "all",
        "Initial coverage",
        children=(ResultNode("fail", requirement="document:study", label="The sleep study"),),
    )
    met = ResultNode(
        "pass",
        "any",
        children=(
            ResultNode("fail", requirement="finding:ahi", label="AHI"),
            ResultNode("pass", requirement="document:prescription", label="Rx"),
        ),
    )
    root = ResultNode("fail", "all", children=(labelled, met))
    lines = request_lines(checks, (AppliedTree("E0601", RULES_CPAP, 1, "client", "", "", root),))
    assert [line.key for line in lines] == ["document:study"]
    assert "This is part of: Initial coverage." in lines[0].why


# ---- the person's lines ---------------------------------------------------------------


def test_a_person_adds_and_removes_lines_and_the_edits_keep() -> None:
    written = request_lines([_check("document", "study", "The sleep study")])
    at = datetime(2026, 11, 29, tzinfo=UTC)
    edits = RequestEdits(
        added=(AddedLine("ab12cd34", "chart_notes", "Notes from the last visit.", USER, at),),
        removed=frozenset({"document:study"}),
        cover_note="Please call us.",
    )
    sending = lines_to_send(written, edits)
    assert [(line.key, line.source) for line in sending] == [("person:ab12cd34", "person")]
    assert sending[0].why == "Notes from the last visit."
    assert edits.digest() and RequestEdits().digest() == ""
    assert edits_of(edits_json(edits)) == edits
    assert edits_json(RequestEdits()) is None


# ---- the written order and the CMN page -------------------------------------------------


def test_the_written_order_uses_only_proven_values_and_leaves_the_rest_blank() -> None:
    proven = proven_values(
        [
            ("patient_first_name", "Testa", "high"),
            ("patient_last_name", "Sampleton", "confirmed"),
            ("patient_dob", "1957-03-04", "medium"),
            ("order_date", "2026-11-02", "high"),
            ("order_date", "2026-11-03", "high"),  # two readings disagree: blank
            ("hcpcs_codes", "E0601", "high"),
            ("hcpcs_codes", "E0562", "low"),
            ("icd10_codes", "G4733", "confirmed"),
            ("physician_name", "Pat Exampleson", "high"),
            ("physician_npi", "1999999984", "low"),
            ("length_of_need", "99", "high"),
        ]
    )
    order = written_order(
        proven,
        supplier_name="Sample Medical Supply",
        supplier_phone="5550100100",
        supplier_fax="5550100101",
        reference="OS-7K3M-9QX2",
        item_codes=["E0601", "E0562"],
    )
    assert order.patient_name == "Testa Sampleton"
    assert order.patient_dob == ""
    assert order.order_date == ""
    assert [item.hcpcs for item in order.items] == ["E0601"]
    assert order.more_items  # E0562 was not proven: a line is left to add it
    assert all(item.quantity == "" and item.description == "" for item in order.items)
    assert order.diagnoses == ("G4733",)
    assert order.prescriber_name == "Pat Exampleson" and order.prescriber_npi == ""
    assert order.length_of_need == "Lifetime (99)"
    assert order.supplier_lines[0] == "Sample Medical Supply"


def test_the_written_order_goes_only_when_the_prescription_or_an_order_detail_is_asked() -> None:
    assert needs_written_order([RequestLine("document:prescription", "Rx", "", "")])
    assert needs_written_order([RequestLine("field:length_of_need", "LON", "", "")])
    assert not needs_written_order([RequestLine("document:study", "Study", "", "")])


def _full_form(cmn: bool):  # type: ignore[no-untyped-def]
    form = order_status_form(
        client_name="Sample Medical Supply",
        client_phone="5550100100",
        client_fax="5550100101",
        doctor_name="Pat Exampleson",
        doctor_fax="5550100199",
        reference="OS-7K3M-9QX2",
        date="Nov 29, 2026",
        patient_initials="T.S.",
        patient_dob="1957-03-04",
        order_number="ORD-000001",
        missing=(),
        lines=request_lines([_check("document", "prescription", "A signed prescription")]),
    )
    order = written_order(
        {}, supplier_name="S", supplier_phone="", supplier_fax="", reference=form.reference
    )
    return with_pages(
        form,
        note="Please send these.",
        written=order,
        cmn=cmn_page(order, ["E0601"], ["Is the AHI 15 or more?"]) if cmn else None,
        client_phone="5550100100",
        client_fax="5550100101",
        doctor_fax="5550100199",
    )


def test_the_cover_sheet_counts_the_pages_and_its_barcode_holds_the_reference() -> None:
    form = _full_form(cmn=False)
    assert form.cover is not None
    assert form.cover.page_count == 3 == form.page_count
    assert form.cover.fax_back == "5550100101"
    assert form.items[0].why and form.items[0].satisfies
    data = PillowFormPrinter().pdf(form)
    assert len(pdfium.PdfDocument(io.BytesIO(data))) == 3
    cover = PillowFormPrinter().form_pages(form)[0]
    pattern = code128(form.reference)
    width = len(pattern) * 3
    top = 2200 - 130 - 130 - 50
    row = [cover.getpixel((x, top + 60)) for x in range(1700 - 130 - width, 1700 - 130)]
    assert decode128("".join("1" if pixel == 0 else "0" for pixel in row[::3])) == form.reference
    assert len(PillowFormPrinter().pngs(form)) == 3


def test_the_cmn_page_is_added_only_when_given() -> None:
    assert _full_form(cmn=True).page_count == 4
    assert _full_form(cmn=False).cmn is None


def test_a_rule_set_keeps_its_cmn_flag_and_writes_it_only_when_true() -> None:
    body = {"requirements": [{"kind": "document", "key": "cmn", "label": "CMN"}], "cmn": True}
    assert validate_requirements(body)["cmn"] is True
    assert "cmn" not in rule_body(tree_of({"requirements": body["requirements"]}))


# ---- through the engine -----------------------------------------------------------------


async def test_the_request_carries_reasons_and_a_cmn_page_only_when_the_rules_say_so() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    sent = world.outbox.all("fax")[0]
    assert sent.attachment is not None
    plain = pdfium.PdfDocument(io.BytesIO(sent.attachment.data))
    assert len(plain) == 2  # cover sheet and form: study and AHI need no written order

    flagged = World()
    flagged.store.rules[RULES_CPAP] = replace(flagged.store.rules[RULES_CPAP], needs_cmn=True)
    await flagged.one(FIRST_PAGE)
    with_cmn = flagged.outbox.all("fax")[0].attachment
    assert with_cmn is not None
    assert len(pdfium.PdfDocument(io.BytesIO(with_cmn.data))) == 3

    view = await world.engine.request_view(TENANT, case.id)
    assert [line.what for line in view.sending] == ["The sleep study", "AHI"]
    assert all(line.why for line in view.sending)
    assert view.page_count == 2 and len(view.pages) == 2
    assert view.already_sent


async def test_send_never_sends_the_same_request_twice_and_an_added_document_is_a_new_one() -> None:
    world = World()
    desk = RequestDesk(world.store, world.engine)
    case = await world.one(FIRST_PAGE)

    actor = Actor(USER, True)
    with pytest.raises(ValidationError, match="already sent"):
        await desk.send(TENANT, actor, case.id)
    assert len(world.outbox.all("fax")) == 1

    await desk.add(TENANT, actor, case.id, document="chart_notes", reason="The last visit notes.")
    view = await desk.send(TENANT, actor, case.id)
    faxes = world.outbox.all("fax")
    assert len(faxes) == 2
    assert "Chart notes" in faxes[1].body
    assert view.already_sent
    with pytest.raises(ValidationError, match="already sent"):
        await desk.send(TENANT, actor, case.id)
    assert len(world.outbox.all("fax")) == 2

    # Removing a line and putting it back is not lost.
    view = await desk.remove(TENANT, actor, case.id, "document:study")
    assert "document:study" not in {line.key for line in view.sending}
    view = await desk.restore(TENANT, actor, case.id, "document:study")
    assert "document:study" in {line.key for line in view.sending}
    with pytest.raises(ValidationError):
        await desk.add(TENANT, actor, case.id, document="remittance", reason="x")
    with pytest.raises(ValidationError):
        await desk.add(TENANT, actor, case.id, document="study", reason="  ")


async def test_at_shadow_send_sends_nothing() -> None:
    world = World(level="shadow")
    desk = RequestDesk(world.store, world.engine)

    case = await world.one(FIRST_PAGE)
    case = world.case(case)
    # Shadow stopped the order before the request: nothing went, and Send cannot make it go.
    assert (case.stage, case.shadow) == ("documents", True)
    with pytest.raises(ValidationError):
        await desk.send(TENANT, Actor(USER, True), case.id)
    assert world.outbox.all("fax") == []


async def test_skip_sends_nothing_and_asks_a_person_to_qualify_by_hand() -> None:
    world = World()
    desk = RequestDesk(world.store, world.engine)

    case = await world.one(FIRST_PAGE)
    view = await desk.skip(TENANT, Actor(USER, True), case.id, "The doctor sent these by mail.")
    assert view.case.doctor_request.skipped == "The doctor sent these by mail."
    case = world.case(case)
    assert case.reason == "qualify_by_hand"
    assert "skipped" in world.open_item(case).detail
    # Only the first request went; nothing more after the skip, even when time passes.
    world.later(days=10)
    await world.engine.run_due(TENANT)
    assert len(world.outbox.all("fax")) == 1


# ---- the outbox ------------------------------------------------------------------------


async def test_the_outbox_lists_doctor_requests_with_number_pages_and_next_reminder() -> None:
    world = World()
    desk = RequestDesk(world.store, world.engine)
    case = await world.one(FIRST_PAGE)
    rows = await desk.outbox(TENANT)
    assert len(rows) == 1
    row = rows[0]
    assert (row.kind, row.status, row.audience) == ("doctor_request", "sent", "doctor")
    assert row.to_number == "5550100199"
    assert row.case_number == case.number
    assert row.pages == 2
    assert row.reference == world.case(case).form_reference
    assert row.next_reminder == world.case(case).wait_until

    world.later(days=4)
    await world.engine.run_due(TENANT)
    rows = await desk.outbox(TENANT)
    assert [r.kind for r in rows] == ["reminder", "doctor_request"]
    assert rows[1].next_reminder is None  # only the newest has the next reminder
    assert [r.kind for r in await desk.outbox(TENANT, OutboxFilter(kind="reminder"))] == [
        "reminder"
    ]
    assert await desk.outbox(TENANT, OutboxFilter(audience="payer")) == []
    assert len(await desk.outbox(TENANT, OutboxFilter(search=case.number))) == 2
    assert len(await desk.outbox(TENANT, OutboxFilter(search="010-0199"))) == 2


def test_the_outbox_filter_matches_status_and_search() -> None:
    at = datetime(2026, 11, 29, tzinfo=UTC)
    rows = [
        OutboxRow("1", UUID(int=1), "IN-000001", at, "Dr. A", "5550100199", "doctor", "fax",
                  "doctor_request", "sent", "OS-AAAA-BBBB"),
        OutboxRow("2", UUID(int=2), "IN-000002", at, "Sample Plan", "5550100300", "payer", "fax",
                  "authorization_packet", "delivery_unknown"),
    ]  # fmt: skip
    assert [r.id for r in filter_outbox(rows, OutboxFilter(status="delivery_unknown"))] == ["2"]
    assert [r.id for r in filter_outbox(rows, OutboxFilter(search="os-aaaa"))] == ["1"]
    assert [r.id for r in filter_outbox(rows, OutboxFilter(search="sample plan"))] == ["2"]


def test_a_rule_set_with_the_flag_reads_back() -> None:
    rule_set = RuleSet(
        RULES_CPAP, "client", "E0601", "", 1, (Requirement("document", "cmn", "CMN"),),
        needs_cmn=True,
    )  # fmt: skip
    assert rule_set.needs_cmn


async def test_the_outbox_lists_an_authorization_packet_to_the_payer_with_its_pages() -> None:
    from connect.modules.intake.tests.test_authorization import (  # pyright: ignore[reportPrivateUsage]
        _set_payer,  # pyright: ignore[reportPrivateUsage]
        _with_pictures,  # pyright: ignore[reportPrivateUsage]
    )

    world = World()
    _with_pictures(world)
    _set_payer(world, route="fax", auth_fax="5550100300")
    case = await world.one()
    rows = await RequestDesk(world.store, world.engine).outbox(
        TENANT, OutboxFilter(audience="payer")
    )
    assert [(r.kind, r.status, r.to_number, r.pages) for r in rows] == [
        ("authorization_packet", "sent", "5550100300", 3)
    ]
    assert rows[0].case_id == case.id
    messages = await world.store.messages(TENANT, case.id)
    assert any(m.kind == "authorization_packet" and m.audience == "payer" for m in messages)
