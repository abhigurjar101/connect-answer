"""The authorization at a glance: the documents checklist the packet's rules give, each
authorization's timeline from its status and log, the masked member ID, and what the
hand-over kept. Synthetic data only."""

from __future__ import annotations

import json
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from connect.integrations.ports import DmeOrder, DmeOrderLine
from connect.modules.intake.domain.auth_progress import (
    NO_TIME,
    STEP_KEYS,
    DocumentChecklist,
    RequiredDocument,
    Timeline,
    document_checklist,
    masked_member_id,
    timeline,
    timelines,
)
from connect.modules.intake.domain.authorization import (
    AuthChannel,
    AuthLogLine,
    Authorization,
    AuthStatus,
    LogAction,
    PacketSource,
    required_kinds,
)
from connect.modules.intake.domain.handover import (
    HandoverRecord,
    handover_from,
    read_back_differences,
)
from connect.modules.intake.domain.orders import Document
from connect.modules.intake.domain.records import OrderExtras, from_dict

T0 = datetime(2026, 11, 20, 15, 0, tzinfo=UTC)
TENANT = UUID(int=1)
CASE = UUID(int=2)
ORDER = UUID(int=3)
FAX = UUID(int=10)
LATER_FAX = UUID(int=11)


def _auth(
    status: AuthStatus = "drafted",
    *,
    channel: AuthChannel = "portal",
    created: datetime = T0,
    **changes: object,
) -> Authorization:
    auth = Authorization(
        id=uuid4(),
        tenant_id=TENANT,
        case_id=CASE,
        order_id=ORDER,
        kind="first",
        payer_id="P1",
        payer_name="Sample Health Plan",
        channel=channel,
        status=status,
        created_at=created,
        updated_at=created,
    )
    return replace(auth, **changes)  # pyright: ignore[reportArgumentType]


def _line(
    auth: Authorization,
    at: datetime,
    action: LogAction,
    status: AuthStatus | None = None,
    channel: AuthChannel = "portal",
) -> AuthLogLine:
    return AuthLogLine(
        id=uuid4(),
        tenant_id=TENANT,
        case_id=CASE,
        authorization_id=auth.id,
        at=at,
        channel=channel,
        action=action,
        result="",
        status=status,
    )


def _states(found: Timeline) -> list[str]:
    return [step.state for step in found.steps]


# ---- the checklist ---------------------------------------------------------------------


def _checklist(*documents: Document, named: tuple[str, ...] = ()) -> DocumentChecklist:
    sources = [PacketSource(document.fax_id or FAX, (document,)) for document in documents]
    return document_checklist(
        required_kinds(named),
        sources,
        rule_documents=named,
        dated={"prescription": "2026-11-18"},
        received={FAX: T0, LATER_FAX: T0 + timedelta(days=2)},
    )


def test_a_complete_checklist_counts_every_document_with_its_date() -> None:
    found = _checklist(
        Document("prescription", (1,)),
        Document("chart_notes", (2, 3)),
        Document("study", (4,), fax_id=LATER_FAX),
        named=("prescription", "chart_notes", "study"),
    )
    assert (found.have, found.need, found.complete, found.from_rules) == (3, 3, True, True)
    assert found.words == "3 of 3 on the order"
    prescription, notes, study = found.documents
    assert (prescription.label, prescription.dated, prescription.received_at) == (
        "Prescription",
        "2026-11-18",
        T0,
    )
    assert (notes.pages, notes.dated) == (2, "")
    assert study.received_at == T0 + timedelta(days=2)


def test_a_missing_document_says_so_and_the_kinds_are_the_packets() -> None:
    named = ("prescription", "chart_notes", "study", "cmn", "face_sheet")
    found = _checklist(
        Document("prescription", (1,)),
        Document("chart_notes", (2,)),
        Document("study", (3,)),
        Document("face_sheet", (4,)),
        named=named,
    )
    # The same kinds, in the same order, as the packet carries.
    assert tuple(d.kind for d in found.documents) == required_kinds(named)
    assert (found.have, found.need, found.complete) == (4, 5, False)
    assert found.words == "4 of 5 on the order"
    missing = next(d for d in found.documents if not d.on_order)
    assert (missing.kind, missing.pages, missing.dated, missing.received_at) == ("cmn", 0, "", None)


def test_with_no_rule_the_packets_usual_documents_are_listed() -> None:
    found = _checklist(Document("prescription", (1,)), named=("not_a_document",))
    assert found.from_rules is False
    assert [d.kind for d in found.documents] == ["prescription", "chart_notes", "study"]
    assert found.words == "1 of 3 on the order"
    # A cover sheet is never counted, as it never goes in a packet.
    assert RequiredDocument("cover_sheet", 1).label == "Cover sheet"
    assert "cover_sheet" not in required_kinds(("cover_sheet",))


# ---- the timeline ----------------------------------------------------------------------


def test_a_draft_waits_at_the_documents_until_all_are_on_the_order() -> None:
    draft = _auth()
    short = DocumentChecklist(
        (RequiredDocument("prescription", 1), RequiredDocument("study", 0)), True
    )
    found = timeline(draft, [], current=True, checklist=short)
    assert [step.key for step in found.steps] == list(STEP_KEYS)
    assert [step.label for step in found.steps] == [
        "Documents collected",
        "Submitted",
        "Under review",
        "Decision",
    ]
    assert _states(found) == ["current", "to_come", "to_come", "to_come"]
    assert found.steps[0].detail == "1 of 2 on the order"
    assert found.steps[0].at is None  # Never guessed.

    full = DocumentChecklist((RequiredDocument("prescription", 1),), True)
    ready = timeline(draft, [], current=True, checklist=full)
    assert _states(ready) == ["done", "current", "to_come", "to_come"]
    assert (ready.result, ready.result_words) == ("", "")


def test_a_pending_portal_request_is_under_review_from_the_first_pending_answer() -> None:
    sent_at = T0 + timedelta(hours=1)
    pending_at = T0 + timedelta(hours=5)
    auth = _auth("pending", submitted_at=sent_at)
    log = [
        _line(auth, pending_at, "checked", "pending"),
        _line(auth, sent_at, "submitted", "submitted"),
    ]
    found = timeline(auth, log, current=True)
    assert _states(found) == ["done", "done", "current", "to_come"]
    assert found.steps[1].at == sent_at
    assert found.steps[2].at == pending_at


def test_an_approval_has_its_number_dates_and_time() -> None:
    sent_at = T0 + timedelta(hours=1)
    decided_at = T0 + timedelta(days=2)
    auth = _auth(
        "approved",
        submitted_at=sent_at,
        number="AUTH-778",
        starts="2026-12-01",
        ends="2027-02-28",
        units=3,
        decided_on="2026-11-22",
    )
    log = [
        _line(auth, sent_at, "submitted", "submitted"),
        _line(auth, decided_at, "checked", "approved"),
    ]
    found = timeline(auth, log)
    assert _states(found) == ["done", "done", "done", "done"]
    decision = found.steps[3]
    assert (decision.at, decision.on) == (decided_at, "2026-11-22")
    assert found.result == "approved"
    assert found.result_words == "Approved, number AUTH-778, 2026-12-01 to 2027-02-28, 3 units."
    # With no "pending" answer, review starts from the recorded submission.
    assert found.steps[2].at == sent_at


def test_a_denial_gives_the_payers_reason() -> None:
    auth = _auth("denied", submitted_at=T0, denial_reason="Not medically necessary.")
    found = timeline(auth, [_line(auth, T0 + timedelta(days=1), "call", "denied", "phone")])
    assert found.result == "denied"
    assert found.result_words == "Denied. Payer's reason: Not medically necessary."
    assert found.steps[3].at == T0 + timedelta(days=1)


def test_more_information_needed_waits_at_the_decision_from_the_newest_ask() -> None:
    auth = _auth("more_info", submitted_at=T0, asked_for="The sleep study.")
    first = _line(auth, T0 + timedelta(days=1), "checked", "more_info")
    again = _line(auth, T0 + timedelta(days=3), "checked", "more_info")
    found = timeline(auth, [again, first])
    assert _states(found) == ["done", "done", "done", "current"]
    assert found.result == "more_info"
    assert found.steps[3].at == T0 + timedelta(days=3)
    assert found.result_words == "More information needed. Payer asked for: The sleep study."


def test_an_answer_to_read_shows_at_the_decision_of_the_current_request() -> None:
    auth = _auth("pending", submitted_at=T0)
    asked = T0 + timedelta(days=1)
    found = timeline(auth, [], current=True, review_since=asked)
    assert _states(found) == ["done", "done", "done", "current"]
    assert (found.result, found.steps[3].at) == ("review", asked)
    assert found.result_words.startswith("Payer's answer to read.")
    # Not the current request: no answer to read there.
    assert timeline(auth, [], current=False, review_since=None).result == ""


def test_fax_under_review_comes_only_from_the_recorded_send() -> None:
    sent_at = T0 + timedelta(hours=2)
    auth = _auth("submitted", channel="fax")
    log = [_line(auth, sent_at, "fax_sent", "submitted", "fax")]
    found = timeline(auth, log)
    assert _states(found) == ["done", "done", "current", "to_come"]
    assert (found.steps[1].at, found.steps[2].at) == (sent_at, sent_at)


def test_phone_without_a_recorded_submission_asks_for_it() -> None:
    auth = _auth("submitted", channel="phone")
    found = timeline(auth, [])
    assert _states(found) == ["done", "current", "to_come", "to_come"]
    assert found.steps[1].detail == "No submission is recorded. Log it."
    assert found.steps[2].at is None

    # A person logged the submission by phone: review starts from it.
    called = T0 + timedelta(hours=3)
    logged = [_line(auth, called, "recorded", "submitted", "phone")]
    found = timeline(auth, logged)
    assert _states(found) == ["done", "done", "current", "to_come"]
    assert found.steps[2].at == called


def test_a_decision_with_no_submission_time_says_none_was_recorded() -> None:
    auth = _auth("approved", channel="phone", number="A1", starts="2026-12-01", ends="2027-01-01")
    found = timeline(auth, [_line(auth, T0, "call", "approved", "phone")])
    assert found.steps[1].state == "done"
    assert (found.steps[1].at, found.steps[1].detail) == (None, NO_TIME)


def test_several_authorizations_each_have_a_timeline_the_current_first() -> None:
    first = _auth("denied", created=T0, submitted_at=T0, denial_reason="No notes.")
    appeal = _auth(
        "pending", created=T0 + timedelta(days=5), kind="appeal", linked_to=first.id, channel="fax"
    )
    cancelled = _auth("cancelled", created=T0 + timedelta(days=2), submitted_at=T0)
    log = [_line(appeal, T0 + timedelta(days=5), "fax_sent", "submitted", "fax")]
    found = timelines(
        [first, cancelled, appeal],
        log,
        current_id=appeal.id,
        checklist=DocumentChecklist((RequiredDocument("prescription", 1),), True),
    )
    assert [t.authorization.id for t in found] == [appeal.id, cancelled.id, first.id]
    assert [t.current for t in found] == [True, False, False]
    assert found[0].steps[0].detail == "1 of 1 on the order"
    assert found[2].steps[0].detail == ""  # Only the current request has the checklist.
    assert (found[1].result, found[1].steps[3].state) == ("cancelled", "done")
    assert found[2].result == "denied"


def test_a_cancelled_draft_did_not_reach_the_other_steps() -> None:
    found = timeline(_auth("cancelled"), [])
    assert _states(found) == ["to_come", "to_come", "to_come", "done"]
    assert found.steps[0].detail == "Not reached: the request was cancelled."


def test_the_member_id_is_masked() -> None:
    assert masked_member_id("ZZT 0001234") == "ending in 1234"
    assert masked_member_id("123") == "on file"
    assert masked_member_id("") == ""


# ---- what the hand-over kept -----------------------------------------------------------


def _dme(**changes: object) -> DmeOrder:
    order = DmeOrder(
        first_name="sam",
        last_name="sampleton",
        birth_date="1960-01-01",
        member_id="ZZT0001234",
        payer_id="P1",
        physician_npi="1234567893",
        lines=(DmeOrderLine("E0601", 1, ("G47.33",)),),
    )
    return replace(order, **changes)  # pyright: ignore[reportArgumentType]


def test_the_read_back_names_what_differed_never_the_values() -> None:
    assert read_back_differences(_dme(), _dme()) == ()
    differed = read_back_differences(
        _dme(), _dme(member_id="OTHER", lines=(DmeOrderLine("E0601", 2, ()),))
    )
    assert differed == ("Member ID", "Items")
    assert "OTHER" not in " ".join(differed)


def test_the_handover_record_is_kept_with_the_order_details() -> None:
    record = HandoverRecord(
        at=T0.isoformat(),
        external_id="ORD-1",
        url="https://dme.example.test/orders/ORD-1",
        patient="created",
        documents_attached=2,
        matched=False,
        differences=("Member ID",),
    )
    extras = replace(OrderExtras(), handover=record)

    stored = json.loads(json.dumps(asdict(extras)))
    assert from_dict(OrderExtras, stored).handover == record
    # An order kept before there was a record reads back with none.
    assert from_dict(OrderExtras, {}).handover is None
    assert handover_from({"at": ""}) is None
    assert handover_from({"at": "x", "documents_attached": True}) == HandoverRecord(at="x")
