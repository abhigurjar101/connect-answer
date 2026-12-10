"""Prior authorization in depth: several authorizations per order, the log, scheduled
status checks, the fax packet, the call log, and the answers to a denial or a request for
more information. All data is invented."""

from __future__ import annotations

import io
from dataclasses import replace
from datetime import date, timedelta
from uuid import UUID

import pytest
from PIL import Image

from connect.modules.intake.domain.authorization import (
    PACKET_KINDS,
    Authorization,
    CallRecord,
    PacketPart,
    PacketSource,
    appeal_days_left,
    appeal_deadline,
    appeal_words,
    check_settings,
    checks_used_up,
    clean_call,
    current,
    move,
    newest_approved,
    next_check,
    packet_cover,
    packet_parts,
    page_count,
    required_kinds,
)
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.compliance import OrderFacts, authorization_in_force
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.domain.orders import Document
from connect.modules.intake.domain.queue import work_status
from connect.modules.intake.domain.rules import Payer
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, World
from connect.platform.common.errors import ValidationError

ACTOR_CASE = UUID("44444444-4444-4444-8444-444444444444")
ORDER = UUID("66666666-6666-4666-8666-666666666666")
FAX_A = UUID("77777777-7777-4777-8777-777777777777")
FAX_B = UUID("88888888-8888-4888-8888-888888888888")
REPLY = (
    "SLEEP STUDY\nPatient: Testa Sampleton\nDOB: 03/04/1957\n"
    "Member ID: {member}\nAHI: 22\nHCPCS: E0601, E0562\n"
)


def _auth(status: str = "drafted", **changes: object) -> Authorization:
    auth = Authorization(
        id=UUID(int=1),
        tenant_id=TENANT,
        case_id=ACTOR_CASE,
        order_id=ORDER,
        kind="first",
        payer_id="SHP01",
        payer_name="Sample Health Plan",
        channel="portal",
        status="drafted",
        created_at=NOW,
        updated_at=NOW,
    )
    return replace(auth, status=status, **changes)  # pyright: ignore[reportArgumentType]


# ---- the domain --------------------------------------------------------------------


def test_status_moves_and_the_ones_refused() -> None:
    draft = _auth()
    submitted = move(draft, "submitted", NOW)
    pending = move(submitted, "pending", NOW)
    assert move(pending, "pending", NOW).status == "pending"  # still pending after a check
    approved = move(pending, "approved", NOW, number="A-1", ends="2027-06-30")
    assert (approved.number, approved.ends) == ("A-1", "2027-06-30")
    assert move(move(pending, "more_info", NOW), "submitted", NOW).status == "submitted"
    for before, after in (
        ("approved", "pending"),
        ("approved", "denied"),
        ("denied", "approved"),
        ("denied", "submitted"),
        ("cancelled", "submitted"),
        ("submitted", "drafted"),
    ):
        with pytest.raises(ValidationError):
            move(_auth(before), after, NOW)  # pyright: ignore[reportArgumentType]
    with pytest.raises(ValidationError, match="already approved"):
        move(approved, "approved", NOW)
    assert move(approved, "cancelled", NOW).status == "cancelled"


def test_the_current_and_the_approval_in_force() -> None:
    first = _auth("denied")
    appeal = _auth(
        "approved", id=UUID(int=2), created_at=NOW + timedelta(days=3), ends="2027-01-31"
    )
    renewal = _auth(
        "approved", id=UUID(int=3), created_at=NOW + timedelta(days=9), ends="2027-12-31"
    )
    dropped = _auth("cancelled", id=UUID(int=4), created_at=NOW + timedelta(days=10))
    assert current([first, appeal, renewal, dropped]) == renewal
    assert newest_approved([first, renewal, appeal]) == renewal
    assert current([dropped]) is None and newest_approved([first]) is None


def test_the_appeal_deadline_and_days_left() -> None:
    denied = date(2026, 11, 20)
    assert appeal_deadline(denied, 60) == date(2027, 1, 19)
    assert appeal_deadline(denied, 0) == date(2026, 11, 21)  # never the same day
    deadline = appeal_deadline(denied, 30)
    assert appeal_days_left(date(2026, 11, 24), deadline) == 26
    assert appeal_words(26) == "26 days left to appeal"
    assert appeal_words(1) == "1 day left to appeal"
    assert appeal_words(0) == "Appeal by today"
    assert appeal_words(-2) == "The appeal deadline passed 2 days ago"


def test_the_check_interval_and_limit() -> None:
    assert next_check(NOW, 24) == NOW + timedelta(hours=24)
    assert not checks_used_up(9, 10) and checks_used_up(10, 10) and checks_used_up(11, 10)
    check_settings(4, 1)
    check_settings(168, 30)
    for hours, limit in ((3, 10), (169, 10), (24, 0), (24, 31)):
        with pytest.raises(ValidationError):
            check_settings(hours, limit)


def test_the_packet_carries_what_the_rules_ask_for_in_reading_order() -> None:
    first = PacketSource(
        FAX_A,
        (
            Document("cover_sheet", (1,)),
            Document("prescription", (2,)),
            Document("insurance", (3,)),
            Document("study", (4, 5)),
        ),
    )
    later = PacketSource(FAX_B, (Document("chart_notes", (1, 2)), Document("study", (3,))))
    kinds = required_kinds(["study", "prescription", "chart_notes", "cover_sheet"])
    assert kinds == ("prescription", "chart_notes", "study")
    parts = packet_parts([first, later], kinds)
    assert [(p.fax_id, p.kind, p.pages) for p in parts] == [
        (FAX_A, "prescription", (2,)),
        (FAX_B, "chart_notes", (1, 2)),
        (FAX_A, "study", (4, 5)),
        (FAX_B, "study", (3,)),
    ]
    assert page_count(parts) == 1 + 6
    assert page_count(parts, letter_pages=1) == 1 + 1 + 6
    assert page_count(parts, letter_pages=3) == 1 + 3 + 6
    assert required_kinds([]) == PACKET_KINDS  # no rule names a document
    cover = packet_cover(
        appeal=True,
        client_name="Sample Medical Supply",
        client_phone="5550100100",
        client_fax="5550100101",
        payer_name="Sample Health Plan",
        payer_fax="5550100300",
        reference="PA-2",
        denial_reference="PA-1",
        date_text="Nov 24, 2026",
        patient_initials="T.S.",
        patient_dob="1957-03-04",
        member_id="ZZT0001234",
        order_number="ORD-000001",
        hcpcs=("E0601",),
        parts=parts,
        letter="Please review again.",
    )
    assert cover.title == "APPEAL OF A DENIED AUTHORIZATION" and cover.page_count == 8
    assert cover.contents[0] == "Appeal letter: 1 page"
    assert "Denied request: PA-1" in cover.about_lines and "Patient: T.S." in cover.about_lines
    assert "CONFIDENTIAL" in cover.notice
    assert not any("Testa" in line for line in cover.about_lines)


def test_a_long_appeal_letter_counts_every_page_on_the_cover() -> None:
    from connect.modules.intake.infrastructure.form_pdf import PillowFormPrinter

    printer = PillowFormPrinter()
    short = "Please review again."
    # One short paragraph per line: 120 lines need more than two pages.
    long = chr(10).join(f"Paragraph {n}: the documents show the need." for n in range(120))
    assert printer.letter_page_count(short) == 1
    pages = printer.letter_page_count(long)
    assert pages >= 2
    part = PacketPart(FAX_A, "prescription", (1, 2))
    cover = packet_cover(
        appeal=True,
        client_name="Sample Medical Supply",
        client_phone="",
        client_fax="",
        payer_name="Sample Health Plan",
        payer_fax="",
        reference="PA-2",
        denial_reference="PA-1",
        date_text="Nov 24, 2026",
        patient_initials="T.S.",
        patient_dob="1957-03-04",
        member_id="ZZT0001234",
        order_number="ORD-000001",
        hcpcs=("E0601",),
        parts=(part,),
        letter=long,
        letter_pages=pages,
    )
    assert cover.page_count == 1 + pages + 2
    assert cover.contents[0] == f"Appeal letter: {pages} pages"
    # The drawn packet has exactly the pages the cover says.
    assert len(printer.packet_pages(cover, [None, None])) == cover.page_count


def test_a_call_record_is_checked() -> None:
    good = CallRecord(NOW, "  Rep   Example ", "C-1", "approved", ends="2027-01-01")
    assert clean_call(good, NOW).contact == "Rep Example"
    for bad, words in (
        (replace(good, contact=" "), "who you spoke to"),
        (replace(good, outcome="cancelled"), "what the payer said"),
        (replace(good, called_at=NOW + timedelta(hours=1)), "future"),
        (replace(good, outcome="denied"), "reason"),
        (replace(good, outcome="more_info"), "asked for"),
        (replace(good, starts="2027-02-01"), "before the start"),
        (replace(good, units=0), "units"),
    ):
        with pytest.raises(ValidationError, match=words):
            clean_call(bad, NOW)


def test_an_older_order_keeps_its_single_end_date() -> None:
    facts = OrderFacts(
        case_id=ACTOR_CASE,
        order_id=ORDER,
        order_number="ORD-1",
        patient_id=UUID(int=9),
        patient="T.S.",
        codes=("E0601",),
        made_on=date(2026, 1, 1),
        authorization_number="OLD-1",
        authorization_ends="2026-12-06",
    )
    assert authorization_in_force(facts) == ("OLD-1", date(2026, 12, 6))
    renewed = replace(facts, approvals=(("A-1", "2026-12-31"), ("A-2", "2027-12-31")))
    assert authorization_in_force(renewed) == ("A-2", date(2027, 12, 31))


def test_the_work_list_says_what_the_authorization_waits_for() -> None:
    assert work_status("authorization", "waiting").key == "auth_submitted"
    assert work_status("authorization", "waiting", waiting_for="auth_doctor").key == (
        "auth_more_info"
    )
    assert work_status("authorization", "needs_person", reason="denial").key == "auth_denied"
    for reason in ("authorization_no_answer", "authorization_call"):
        assert work_status("authorization", "needs_person", reason=reason).key == "auth_call"
    assert work_status("authorization", "needs_person", reason="approve_step").key == (
        "auth_pending"
    )


# ---- the engine --------------------------------------------------------------------


class Pictures:
    """Page pictures for a text fax: a blank page each."""

    def count(self, data: bytes, content_type: str) -> int:
        return len(data.split(b"\f"))

    def render(self, data: bytes, content_type: str, page: int, *, width: int) -> bytes:
        out = io.BytesIO()
        Image.new("L", (width // 4, width // 3), 255).save(out, format="PNG")
        return out.getvalue()


def _with_pictures(world: World) -> None:
    world.engine._outside = replace(world.outside, pages=Pictures())  # pyright: ignore[reportPrivateUsage]


def _set_payer(world: World, **changes: object) -> None:
    world.payer_list = [
        replace(p, **changes) if p.payer_id == "SHP01" else p  # pyright: ignore[reportArgumentType]
        for p in world.payer_list
    ]


async def _settle(world: World, case: Case, action: str, **values: str) -> Case:
    item = world.open_item(case)
    return await world.engine.resolve(TENANT, item.id, Resolution(action, values), by=USER)


def _auths(world: World, case: Case) -> list[Authorization]:
    return sorted(
        (a for a in world.auth_store.rows.values() if a.case_id == case.id),
        key=lambda a: a.created_at,
    )


def _log(world: World, case: Case) -> list[tuple[str, str]]:
    return [(line.action, line.result) for line in world.auth_store.log if line.case_id == case.id]


async def test_pending_is_checked_on_the_interval_until_approved() -> None:
    world = World()
    world.set_settings(auth_check_hours=12)
    case = await world.one()
    assert (case.stage, case.state, case.waiting_for) == (
        "authorization",
        "waiting",
        "authorization",
    )
    [auth] = _auths(world, case)
    assert (auth.kind, auth.channel, auth.status) == ("first", "portal", "pending")
    assert auth.next_check == world.clock + timedelta(hours=12)
    assert case.wait_until == auth.next_check
    world.later(hours=11)
    assert await world.engine.run_due(TENANT) == 0  # not due yet
    world.later(hours=2)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.stage == "registration"
    [auth] = _auths(world, case)
    assert (auth.status, auth.starts, auth.ends, auth.units) == (
        "approved",
        "2026-12-01",
        "2027-11-30",
        1,
    )
    assert auth.decided_on == "2026-11-23" and auth.checks == 1  # 23:00 in New York
    assert [action for action, _result in _log(world, case)] == ["submitted", "checked"]
    assert _log(world, case)[1][1].startswith("Portal check: Approved")
    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    assert (order.authorization_number, order.authorization_expires) == (auth.number, "2027-11-30")
    assert case.step("authorization").level == "high"  # pyright: ignore[reportOptionalMemberAccess]


async def test_the_limit_raises_an_item_and_a_call_settles_it() -> None:
    world = World()
    world.set_settings(auth_check_limit=2)
    case = await world.one(CPAP_FAX.replace("ZZT0001234", "PEND000001"))
    for _ in range(2):
        world.later(hours=25)
        await world.engine.run_due(TENANT)
    case = world.case(case)
    assert (case.stage, case.reason) == ("authorization", "authorization_no_answer")
    assert "after 2 status checks" in case.detail
    assert world.authorization.checks == 2
    item = world.open_item(case)
    assert [c.key for c in item.choices] == ["record_call", "check_again", "close"]
    # No more checks while a person is asked.
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    assert world.authorization.checks == 2
    case = await _settle(
        world,
        case,
        "record_call",
        called_at="2026-11-25",
        contact="Rep Example",
        reference="CALL-9",
        outcome="approved",
        number="A-778",
        ends="12/31/2027",
        units="2",
        note="Approved on the phone.",
    )
    assert case.stage == "registration"
    [auth] = _auths(world, case)
    assert (auth.status, auth.number, auth.ends, auth.units) == (
        "approved",
        "A-778",
        "2027-12-31",
        2,
    )
    call = world.auth_store.log[-1]
    assert (call.action, call.contact, call.by, call.note) == (
        "call",
        "Rep Example",
        USER,
        "Approved on the phone.",
    )
    assert case.step("authorization").level == "confirmed"  # pyright: ignore[reportOptionalMemberAccess]
    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    assert order.authorization_expires == "2027-12-31"


async def test_a_denial_answered_by_resubmitting() -> None:
    world = World()
    case = await world.one(CPAP_FAX.replace("ZZT0001234", "DENY000123"))
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.reason == "denial"
    [denied] = _auths(world, case)
    assert denied.denial_reason == "Not medically necessary."
    assert denied.appeal_by == "2027-01-23"  # 60 days by default
    assert "60 days left to appeal" in case.detail
    case = await _settle(world, case, "resubmit")
    first, again = _auths(world, case)
    assert (again.kind, again.linked_to, again.status) == ("resubmission", first.id, "pending")
    assert len(world.authorization.submitted) == 2  # a new request, a new key


async def test_a_denial_answered_by_an_appeal_packet() -> None:
    world = World()
    _with_pictures(world)
    _set_payer(world, appeal_days=30)
    case = await world.one(CPAP_FAX.replace("ZZT0001234", "DENY000123"))
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = await _settle(world, world.case(case), "appeal")
    # No fax number for the payer: a person sends it.
    assert case.reason == "authorization_not_submitted"
    assert "no fax number" in case.detail
    _set_payer(world, auth_fax="5550100300")
    case = await _settle(world, case, "retry")
    first, appeal = _auths(world, case)
    assert (appeal.kind, appeal.linked_to, appeal.channel, appeal.status) == (
        "appeal",
        first.id,
        "fax",
        "submitted",
    )
    [sent] = [s for s in world.outbox.all("fax") if s.to == "5550100300"]
    assert sent.attachment is not None and sent.attachment.data.startswith(b"%PDF")
    assert sent.subject.startswith("Appeal of a denied authorization")
    assert ("fax_sent", "Appeal of 4 pages faxed to the payer.") in _log(world, case)
    assert (case.stage, case.state, case.waiting_for) == (
        "authorization",
        "waiting",
        "authorization_fax",  # sent by fax: "Auth, fax sent" on the work list
    )


async def test_patient_pays_only_when_the_client_allows_it() -> None:
    world = World()
    case = await world.one(CPAP_FAX.replace("ZZT0001234", "DENY000123"))
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    with pytest.raises(ValidationError):
        await _settle(world, case, "self_pay")
    world.set_settings(self_pay_allowed=True)
    await world.engine._withdraw(case, "authorization", "test")  # pyright: ignore[reportPrivateUsage]
    await world.store.save_case(replace(case, state="running"))
    case = await world.engine.advance(TENANT, case.id)
    assert "self_pay" in [c.key for c in world.open_item(case).choices]
    case = await _settle(world, case, "self_pay")
    assert case.stage == "registration"


async def test_a_denial_can_close_the_order() -> None:
    world = World()
    case = await world.one(CPAP_FAX.replace("ZZT0001234", "DENY000123"))
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = await _settle(world, world.case(case), "close")
    assert case.state == "closed"


async def test_more_information_asks_the_doctor_then_resubmits() -> None:
    world = World()
    member = "MOREINFO01"
    case = await world.one(CPAP_FAX.replace("ZZT0001234", member))
    faxes = len(world.outbox.all("fax"))
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert (case.stage, case.state, case.waiting_for) == ("authorization", "waiting", "auth_doctor")
    assert work_status(case.stage, case.state, waiting_for=case.waiting_for).key == "auth_more_info"
    [auth] = _auths(world, case)
    assert (auth.status, auth.asked_for) == ("more_info", "Send the full sleep study report.")
    request = world.outbox.all("fax")[-1]
    assert len(world.outbox.all("fax")) == faxes + 1
    assert "Send the full sleep study report." in request.body and "Testa" not in request.body
    # The doctor's reply is filed on the order: Intake resubmits at Automatic.
    filed = await world.one(REPLY.format(member=member))
    assert filed.filed_on == case.order_id
    case = world.case(case)
    [auth] = _auths(world, case)
    assert (auth.status, auth.reply_filed) == ("pending", False)
    assert len(world.authorization.submitted) == 2
    assert [a for a, _ in _log(world, case)] == [
        "submitted",
        "checked",
        "doctor_asked",
        "submitted",
    ]
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    assert world.case(case).stage == "registration"


async def test_more_information_at_suggest_waits_for_a_person_to_resubmit() -> None:
    world = World()
    world.set_settings(
        autonomy={**world.store.agents[TENANT].settings.autonomy, "prior_auth_assistant": "suggest"}
    )
    member = "MOREINFO02"
    case = await world.one(CPAP_FAX.replace("ZZT0001234", member))
    case = await _settle(world, case, "approve")  # the first submission
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    assert world.case(case).waiting_for == "auth_doctor"
    await world.one(REPLY.format(member=member))
    case = world.case(case)
    assert case.reason == "authorization_more_info"
    assert [c.key for c in world.open_item(case).choices] == ["resubmit", "ask_doctor", "close"]
    case = await _settle(world, case, "resubmit")
    assert len(world.authorization.submitted) == 2
    assert _auths(world, case)[0].status == "pending"


async def test_no_reply_from_the_doctor_goes_to_a_person() -> None:
    world = World()
    case = await world.one(CPAP_FAX.replace("ZZT0001234", "MOREINFO03"))
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    world.later(days=4)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.reason == "authorization_more_info" and "No reply yet" in case.detail
    before = len(world.outbox.all("fax"))
    case = await _settle(world, case, "ask_doctor")
    assert len(world.outbox.all("fax")) == before + 1  # asked again, with its own key
    assert case.waiting_for == "auth_doctor"


async def test_shadow_sends_nothing_and_says_what_it_would_do() -> None:
    world = World(level="shadow")
    case = await world.one()
    assert case.state == "done" and case.shadow and case.stage == "authorization"
    assert world.authorization.submitted == {}
    assert [a for a, _ in _log(world, case)] == ["held"]
    # A fax payer in Shadow: no packet leaves either.
    fax_world = World(level="shadow")
    _with_pictures(fax_world)
    _set_payer(fax_world, route="fax", auth_fax="5550100300")
    faxed = await fax_world.one()
    assert faxed.shadow and fax_world.outbox.all("fax") == []
    assert [a for a, _ in _log(fax_world, faxed)] == ["held"]


async def test_a_fax_payer_gets_the_packet_and_is_counted_not_checked() -> None:
    world = World()
    _with_pictures(world)
    world.set_settings(auth_check_limit=2)
    _set_payer(world, route="fax", auth_fax="5550100300")
    case = await world.one()
    [sent] = [s for s in world.outbox.all("fax") if s.to == "5550100300"]
    assert sent.subject.startswith("Prior authorization request")
    assert sent.attachment is not None
    # The cover, the prescription and the study.
    assert ("fax_sent", "Packet of 3 pages faxed to the payer.") in _log(world, case)
    for _ in range(2):
        world.later(hours=25)
        await world.engine.run_due(TENANT)
    assert world.case(case).reason == "authorization_no_answer"
    assert world.authorization.checks == 0  # a fax cannot be checked through the portal


async def test_a_packet_with_pages_that_cannot_be_drawn_is_not_sent() -> None:
    world = World()  # a text fax has no page pictures
    _set_payer(world, route="fax", auth_fax="5550100300")
    case = await world.one()
    assert case.reason == "authorization_not_submitted"
    assert "could not be added" in case.detail
    assert [s for s in world.outbox.all("fax") if s.to == "5550100300"] == []
    name, data = await world.engine.packet_for(TENANT, case.id)
    assert name.startswith("authorization-packet-") and data.startswith(b"%PDF")
    case = await _settle(world, case, "sent_by_hand", reference="FAX-1", channel="fax")
    [auth] = _auths(world, case)
    assert (auth.status, auth.reference, auth.channel) == ("submitted", "FAX-1", "fax")
    assert case.waiting_for == "authorization_fax"


async def test_a_phone_payer_asks_a_person_to_call() -> None:
    world = World()
    _set_payer(world, route="call")
    case = await world.one()
    assert case.reason == "authorization_call"
    assert work_status(case.stage, case.state, reason=case.reason).key == "auth_call"
    case = await world.engine.record_call(
        TENANT,
        case.id,
        CallRecord(world.clock, "Rep Example", "C-2", "more_info", asked_for="Chart notes."),
        by=USER,
    )
    [auth] = _auths(world, case)
    assert (auth.channel, auth.status, auth.asked_for) == ("phone", "more_info", "Chart notes.")
    assert case.waiting_for == "auth_doctor"  # the doctor was asked
    assert world.store.needs and all(i.state != "open" for i in world.store.needs.values())


async def test_a_person_logs_a_submission_and_checks_now() -> None:
    world = World()
    world.engine._outside = replace(world.outside, authorization=None)  # pyright: ignore[reportPrivateUsage]
    case = await world.one()
    assert case.reason == "not_connected"  # no port: a person from the start, as before
    case = await world.engine.record_submission(
        TENANT, case.id, channel="portal", submitted_at=world.clock, reference="AV-1", by=USER
    )
    [auth] = _auths(world, case)
    assert (auth.status, auth.reference) == ("submitted", "AV-1")
    assert case.state == "waiting"
    with pytest.raises(ValidationError):
        await world.engine.record_submission(
            TENANT,
            case.id,
            channel="post",
            submitted_at=world.clock,
            reference="",
            by=USER,
        )
    case = await world.engine.check_now(TENANT, case.id)
    [auth] = _auths(world, case)
    assert auth.checks == 1  # counted: there is no portal to ask


async def test_an_order_submitted_before_this_batch_is_not_submitted_again() -> None:
    world = World()
    case = await world.one()
    # As an older case was kept: no authorization rows, the reference on the case.
    world.auth_store.rows.clear()
    world.auth_store.log.clear()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.stage == "registration"
    assert len(world.authorization.submitted) == 1
    [auth] = _auths(world, case)
    assert auth.status == "approved"


async def test_the_end_date_reaches_the_compliance_list() -> None:
    world = World()
    case = await world.one()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.patient_id is not None
    [auth] = _auths(world, case)
    await world.auth_store.save(replace(auth, ends="2026-12-10", number="AV-77"))
    monitor = await world.compliance().monitor(TENANT)
    [row] = monitor.lists["authorization"]
    assert (row.reference, row.due, row.patient) == ("AV-77", date(2026, 12, 10), "T.S.")


async def test_activity_carries_no_patient_detail() -> None:
    world = World()
    case = await world.one(CPAP_FAX.replace("ZZT0001234", "MOREINFO04"))
    await world.patients.save_consent(
        TENANT,
        case.patient_id,  # pyright: ignore[reportArgumentType]
        Consent(text=True, phone="5550100142"),
    )
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    said = " ".join(world.said()).casefold()
    for secret in ("testa", "sampleton", "1957", "moreinfo04", "sleep study report"):
        assert secret not in said


def test_payer_days_to_appeal_are_checked() -> None:
    assert Payer("X", "X").appeal_days == 60


def test_the_printer_draws_one_page_per_page_counted() -> None:
    from connect.modules.intake.infrastructure.form_pdf import PillowFormPrinter

    parts = packet_parts(
        [PacketSource(FAX_A, (Document("prescription", (1,)), Document("study", (2, 3))))],
        PACKET_KINDS,
    )
    cover = packet_cover(
        appeal=False,
        client_name="Sample Medical Supply",
        client_phone="",
        client_fax="",
        payer_name="Sample Health Plan",
        payer_fax="5550100300",
        reference="ORD-000001",
        denial_reference="",
        date_text="Nov 24, 2026",
        patient_initials="T.S.",
        patient_dob="",
        member_id="",
        order_number="ORD-000001",
        hcpcs=(),
        parts=parts,
    )
    png = io.BytesIO()
    Image.new("L", (40, 50), 255).save(png, format="PNG")
    printer = PillowFormPrinter()
    pages = printer.packet_pages(cover, [png.getvalue(), None, png.getvalue()])
    assert len(pages) == cover.page_count == 4
    assert printer.packet(cover, [None, None, None]).startswith(b"%PDF")
