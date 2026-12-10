"""Review fixes in the engine: the background pass keeps each unit of work on its own, a
person's "Try again" sends again, Shadow always stops, and the authorization, setup and
close fixes. Synthetic data only."""

from __future__ import annotations

import copy
from collections.abc import Sequence
from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from structlog.testing import capture_logs

from connect.integrations.ports import OutsideSystemError
from connect.modules.intake.application.authorizations import AuthorizationDesk
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.engine import (
    CLOSED_WITH_NOTE,
    CONFIRM_TIME,
    OTHER_TIME,
    Checkpoint,
)
from connect.modules.intake.domain.authorization import Authorization, CallRecord
from connect.modules.intake.domain.case import Case, Choice, NeedsYou, Resolution
from connect.modules.intake.domain.compliance import (
    AUTO_ASK_LIMIT,
    ComplianceRow,
    may_ask_automatically,
)
from connect.modules.intake.domain.messages import Consent, SentMessage
from connect.modules.intake.domain.setup import Appointment
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, MemoryStore, World
from connect.platform.common.errors import ConflictError, ValidationError

PARTIAL = CPAP_FAX.split("\f")[0]
"""The order form alone: the doctor is asked for the rest."""
OTHER = PARTIAL.replace("Testa Sampleton", "Riley Fixture").replace("ZZT0001234", "TEST555000")
ACTOR = Actor(USER, administrator=False)


class Transactions:
    """The memory store as a database: `keep` commits what it holds, `undo` puts back what
    was last committed. What went to the outbox stays sent, as in the real world."""

    def __init__(self, store: MemoryStore) -> None:
        self.store = store
        self.keeps = 0
        self.undos = 0
        self._kept = self._copy()

    def _copy(self) -> dict[str, object]:
        return {
            name: copy.deepcopy(value)
            for name, value in vars(self.store).items()
            if isinstance(value, dict | list | set)
        }

    async def keep(self) -> None:
        self._kept = self._copy()
        self.keeps += 1

    async def undo(self) -> None:
        for name, value in self._kept.items():
            setattr(self.store, name, copy.deepcopy(value))
        self.undos += 1

    @property
    def checkpoint(self) -> Checkpoint:
        return Checkpoint(keep=self.keep, undo=self.undo)


async def _settle(world: World, case: Case, action: str, note: str = "", **values: str) -> Case:
    item = world.open_item(case)
    return await world.engine.resolve(TENANT, item.id, Resolution(action, values, note), by=USER)


async def _no_reply_from_doctor(world: World, case: Case) -> Case:
    """Wait out every reminder to the doctor: then a person is asked."""
    for _ in range(3):
        world.later(days=3)
        await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.reason == "doctor_not_responding", case.detail
    return case


# ---- A1: one unit at a time on the background pass -----------------------------------------


async def test_an_order_that_fails_on_the_pass_is_taken_back_alone_and_never_resends_others() -> (
    None
):
    world = World()
    first = await world.one(PARTIAL)
    second = await world.one(OTHER)
    assert first.waiting_for == second.waiting_for == "doctor"
    faxes = len(world.outbox.all("fax"))
    world.later(days=3)
    real = world.store.save_case

    async def broken(case: Case) -> None:
        if case.id == second.id:
            raise RuntimeError("the database refused the row for Riley Fixture")
        await real(case)

    world.store.save_case = broken  # pyright: ignore[reportAttributeAccessIssue]
    database = Transactions(world.store)
    with capture_logs() as logs:
        picked = await world.engine.run_due(TENANT, checkpoint=database.checkpoint)
    assert picked == 2
    # The first doctor got the reminder and it is kept; the second order is taken back.
    assert world.case(first).attempts == 2
    assert (world.case(second).attempts, world.case(second).state) == (1, "waiting")
    assert len(world.outbox.all("fax")) == faxes + 1
    assert database.undos == 1 and database.keeps >= 2
    failed = [entry for entry in logs if entry["event"] == "intake.unit_failed"]
    assert failed == [
        {
            "event": "intake.unit_failed",
            "unit": "case",
            "id": str(second.id),
            "error": "RuntimeError",
            "log_level": "warning",
        }
    ]
    # The next pass sends the second reminder once, and never the first one again.
    world.store.save_case = real  # pyright: ignore[reportAttributeAccessIssue]
    await world.engine.run_due(TENANT, checkpoint=database.checkpoint)
    assert len(world.outbox.all("fax")) == faxes + 2


async def test_a_message_that_fails_on_the_pass_does_not_stop_the_others() -> None:
    world = World()
    rows = [
        SentMessage(
            id=uuid4(),
            tenant_id=TENANT,
            case_id=uuid4(),
            audience="patient",
            channel="text",
            kind="follow_up",
            status="scheduled",
            created_at=NOW,
            send_at=NOW,
            key=f"person:{number}:text",
        )
        for number in range(2)
    ]
    for row in rows:
        await world.store.add_message(row)
    tried: list[UUID] = []

    async def flaky(message: SentMessage) -> SentMessage:
        tried.append(message.id)
        if message.id == rows[0].id:
            raise RuntimeError("boom")
        return message

    world.engine._deliver_scheduled = flaky  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    database = Transactions(world.store)
    assert await world.engine.deliver_due(TENANT, checkpoint=database.checkpoint) == 2
    assert sorted(tried) == sorted(row.id for row in rows)
    assert database.undos == 1
    # Without a checkpoint (a person's request) the error still reaches the caller.
    with pytest.raises(RuntimeError):
        await world.engine.deliver_due(TENANT)


async def _finished(world: World) -> Case:
    """An order handed over and supplied, with an authorization and a prescription that
    run out soon, as the compliance tests make one."""
    case = await world.one()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.patient_id is not None
    await world.patients.save_consent(
        TENANT, case.patient_id, Consent(text=True, phone="5550100142")
    )
    await _settle(world, case, "retry")
    await world.engine.event(TENANT, case.id, "registered")
    case = await world.engine.event(TENANT, case.id, "setup_done")
    assert case.state == "done" and case.order_id is not None
    order = world.store.orders[case.order_id]
    world.store.orders[order.id] = replace(
        order,
        authorization_expires="2026-12-06",
        authorization_number="AV-0001",
        signed_date="2025-12-10",
        extras=replace(order.extras, length_of_need=12),
    )
    for auth in await world.authorizations.for_case(TENANT, case.id):
        if auth.status == "approved":
            await world.auth_store.save(replace(auth, ends="2026-12-06", number="AV-0001"))
    return case


async def test_a_compliance_request_with_no_way_to_send_is_a_problem_not_a_crash() -> None:
    world = World()
    await _finished(world)
    world.engine._outside = replace(world.outside, fax=None)  # pyright: ignore[reportPrivateUsage]
    desk = world.compliance()
    monitor = await desk.monitor(TENANT)
    result = await desk.ask(TENANT, ACTOR, [monitor.lists["authorization"][0].key])
    assert result.sent == 0
    assert len(result.problems) == 1 and "not sent" in result.problems[0]
    rows = [m for m in world.store.message_rows.values() if m.kind == "compliance_request"]
    assert [m.status for m in rows] == ["not_connected"]


async def test_a_compliance_order_that_fails_on_the_pass_is_taken_back_and_reported() -> None:
    world = World()
    await _finished(world)
    world.set_settings(compliance_auto=True)

    async def broken(*args: object, **kwargs: object) -> SentMessage:
        raise RuntimeError("boom")

    world.engine.compliance_request = broken  # pyright: ignore[reportAttributeAccessIssue]
    database = Transactions(world.store)
    result = await world.compliance().auto(TENANT, checkpoint=database.checkpoint)
    assert result is not None and result.sent == 0
    assert result.problems and "could not be sent now" in result.problems[0]
    assert database.undos == 1


# ---- A12: one person at a time on an order ---------------------------------------------------


async def test_answering_an_item_holds_the_order_and_reads_the_item_again() -> None:
    world = World()
    case = await _no_reply_from_doctor(world, await world.one(PARTIAL))
    item = world.open_item(case)
    real = world.store.lock_case

    async def first_one_wins(tenant_id: UUID, case_id: UUID) -> Case | None:
        # The other person's answer was saved while this one waited for the order.
        world.store.needs[item.id] = replace(world.store.needs[item.id], state="resolved")
        return await real(tenant_id, case_id)

    world.store.lock_case = first_one_wins  # pyright: ignore[reportAttributeAccessIssue]
    with pytest.raises(ConflictError, match="already settled"):
        await world.engine.resolve(TENANT, item.id, Resolution("retry"), by=USER)
    assert world.store.case_locks == [case.id]


async def test_two_compliance_asks_at_once_fax_the_doctor_once() -> None:
    world = World()
    case = await _finished(world)
    desk = world.compliance()
    monitor = await desk.monitor(TENANT)
    key = monitor.lists["authorization"][0].key
    real = world.store.lock_case

    async def other_went_first(tenant_id: UUID, case_id: UUID) -> Case | None:
        # The other request was sent and saved while this one waited for the order.
        await world.store.add_message(
            SentMessage(
                id=uuid4(),
                tenant_id=TENANT,
                case_id=case_id,
                audience="doctor",
                channel="fax",
                kind="compliance_request",
                status="sent",
                created_at=world.clock,
                key=f"compliance:{key}",
            )
        )
        return await real(tenant_id, case_id)

    world.store.lock_case = other_went_first  # pyright: ignore[reportAttributeAccessIssue]
    before = len(world.outbox.all("fax"))
    result = await desk.ask(TENANT, ACTOR, [key])
    assert (result.sent, result.skipped) == (0, (key,))
    assert len(world.outbox.all("fax")) == before
    assert world.store.case_locks[-1] == case.id


# ---- A4: "Try again" sends again ---------------------------------------------------------


async def test_try_again_after_the_doctor_did_not_answer_faxes_the_doctor_again() -> None:
    world = World()
    case = await _no_reply_from_doctor(world, await world.one(PARTIAL))
    before = len(world.outbox.all("fax"))
    case = await _settle(world, case, "retry")
    assert (case.state, case.waiting_for, case.attempts) == ("waiting", "doctor", 1)
    assert len(world.outbox.all("fax")) == before + 1
    assert world.said(case)[-1] == "Request faxed to the doctor with the order status form."
    # A second "Try again" later is another round again.
    case = await _no_reply_from_doctor(world, case)
    before = len(world.outbox.all("fax"))
    await _settle(world, case, "retry")
    assert len(world.outbox.all("fax")) == before + 1


async def test_try_again_after_the_patient_did_not_answer_sends_the_link_again() -> None:
    world = World()
    case = await world.one()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.patient_id is not None
    await world.patients.save_consent(
        TENANT, case.patient_id, Consent(text=True, phone="5550100142")
    )
    case = await _settle(world, case, "retry")
    assert case.waiting_for == "patient"
    for _ in range(3):
        world.later(days=2)
        await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.reason == "patient_not_responding"
    texts = len(world.outbox.all("text"))
    case = await _settle(world, case, "retry")
    assert len(world.outbox.all("text")) == texts + 1
    assert world.said(case)[-1] == "Registration link sent."


# ---- A5, A6: Shadow always stops, and a stopped order is not followed up ------------------


async def test_an_old_approval_never_beats_shadow() -> None:
    world = World()
    case = await world.one(PARTIAL)
    world.store.cases[case.id] = replace(
        world.case(case), marks=world.case(case).marks | {"approved:documents"}
    )
    settings = world.store.agents[TENANT].settings
    world.set_settings(autonomy={**settings.autonomy, "document_chaser": "shadow"})
    before = len(world.outbox.all("fax"))
    world.later(days=3)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert len(world.outbox.all("fax")) == before
    assert (case.state, case.shadow) == ("done", True)


async def test_an_approval_is_used_once() -> None:
    world = World()
    settings = world.store.agents[TENANT].settings
    world.set_settings(autonomy={**settings.autonomy, "prior_auth_assistant": "suggest"})
    case = await world.one()
    assert (case.stage, case.reason) == ("authorization", "approve_step")
    case = await _settle(world, case, "approve")
    assert len(world.authorization.submitted) == 1
    assert "approved:authorization" not in case.marks
    # A later submission of the same order asks for approval again.
    assert case.order_id is not None
    world.later(hours=1)
    await world.auth_store.save(
        Authorization(
            id=uuid4(),
            tenant_id=TENANT,
            case_id=case.id,
            order_id=case.order_id,
            kind="resubmission",
            payer_id="SHP01",
            payer_name="Sample Health Plan",
            channel="portal",
            status="drafted",
            created_at=world.clock,
            updated_at=world.clock,
        )
    )
    world.store.cases[case.id] = replace(world.case(case), state="running", wait_until=None)
    case = await world.engine.advance(TENANT, case.id)
    assert case.reason == "approve_step"
    assert len(world.authorization.submitted) == 1


async def test_an_order_stopped_in_shadow_keeps_no_wait_and_gets_no_follow_up() -> None:
    world = World()
    case = await world.one(PARTIAL)
    assert case.patient_id is not None
    await world.patients.save_consent(
        TENANT, case.patient_id, Consent(text=True, phone="5550100142")
    )
    settings = world.store.agents[TENANT].settings
    world.set_settings(autonomy={**settings.autonomy, "document_chaser": "shadow"})
    world.later(days=3)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert (case.state, case.wait_until, case.waiting_for) == ("done", None, "")
    # Even an order kept with a wait from before the fix is not followed up.
    world.store.cases[case.id] = replace(case, wait_until=world.clock, waiting_for="follow_up")
    world.later(days=3)
    await world.engine.run_due(TENANT)
    assert not [m for m in world.store.message_rows.values() if m.kind == "follow_up"]
    assert world.case(case).wait_until is None


# ---- A8: failed tries start again after a success ------------------------------------------


class Mailer:
    def __init__(self) -> None:
        self.fail = True
        self.sent = 0

    def send(self, *, to: str, subject: str, body: str) -> str:
        if self.fail:
            raise RuntimeError("the mail server is down")
        self.sent += 1
        return f"mail-{self.sent}"


async def test_failed_tries_start_again_once_a_send_goes_through() -> None:
    world = World()
    mailer = Mailer()
    world.engine._outside = replace(world.outside, email=mailer)  # pyright: ignore[reportPrivateUsage]
    world.set_settings(fax_gateway="@fax.example")
    case = await world.one(PARTIAL)
    assert (case.state, case.retries) == ("waiting", 1)
    mailer.fail = False
    world.later(minutes=1)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert (case.waiting_for, case.retries, mailer.sent) == ("doctor", 0, 1)


# ---- A9: a failed text does not stop the email --------------------------------------------


class TextDown:
    """Patient messaging whose texts fail; email goes through the outbox."""

    def __init__(self, world: World) -> None:
        self._outbox = world.outbox

    def send(self, *, channel: str, to: str, body: str, idempotency_key: str) -> str:
        if channel == "text":
            raise OutsideSystemError("Twilio refused the text (500).")
        return self._outbox.send(channel=channel, to=to, body=body, idempotency_key=idempotency_key)


async def test_a_failed_text_does_not_stop_the_email() -> None:
    world = World()
    case = await world.one()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.patient_id is not None
    await world.patients.save_consent(
        TENANT,
        case.patient_id,
        Consent(text=True, email=True, phone="5550100142", email_address="patient@example.test"),
    )
    world.use_provider(TextDown(world))
    case = await _settle(world, case, "retry")
    assert len(world.outbox.all("email")) == 1
    rows = {m.channel: m.status for m in world.store.message_rows.values() if m.case_id == case.id}
    assert rows["text"] == "failed" and rows["email"] != "failed"
    # The step is retried for the text, and the email is not sent a second time.
    assert (world.case(case).state, world.case(case).retries) == ("waiting", 1)
    world.later(minutes=1)
    await world.engine.run_due(TENANT)
    assert len(world.outbox.all("email")) == 1


# ---- B1, B2: checks run ahead ----------------------------------------------------------------


async def test_a_check_run_ahead_is_not_used_after_the_payer_or_member_changed() -> None:
    world = World()
    case = await world.one(PARTIAL)
    ahead = case.checked_ahead("eligibility", world.clock)
    assert ahead is not None and ahead.payer_id == case.payer_id
    moved = replace(case, payer_id="DEMO2")
    assert moved.checked_ahead("eligibility", world.clock) is None
    other_member = world.engine.with_values(case, {"member_id": "TEST999999"})
    assert other_member.checked_ahead("eligibility", world.clock) is None
    # A check kept before the payer and member were recorded counts, as it did.
    old = replace(
        case,
        payer_id="DEMO2",
        ahead=tuple(replace(c, payer_id=None, member_id=None) for c in case.ahead),
    )
    assert old.checked_ahead("eligibility", world.clock) is not None


async def test_same_or_similar_is_not_asked_ahead_when_eligibility_failed() -> None:
    world = World()
    case = await world.one(PARTIAL.replace("ZZT0001234", "UNKNOWN01"))
    assert case.waiting_for == "doctor"
    assert "same_similar" not in [check.stage for check in case.ahead]


class BrokenFax:
    def send(self, **kwargs: object) -> str:
        raise RuntimeError("the fax line crashed")


async def test_checks_run_ahead_are_kept_when_the_doctor_request_then_fails() -> None:
    world = World()
    world.engine._outside = replace(world.outside, fax=BrokenFax())  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(RuntimeError):
        await world.one(PARTIAL)
    [case] = world.store.cases.values()
    assert {check.stage for check in case.ahead} >= {"eligibility", "authorization"}


# ---- B8, B9: what a person may send ---------------------------------------------------------


async def test_typed_values_answer_only_the_confirm_fields_item() -> None:
    world = World()
    case = await _no_reply_from_doctor(world, await world.one(PARTIAL))
    with pytest.raises(ValidationError, match="not offered"):
        await _settle(world, case, "values", physician_fax="5550100100")
    with pytest.raises(ValidationError, match="active payers"):
        await _settle(world, case, "retry", payer_id="NOT-A-PAYER")
    assert world.case(case).reason == "doctor_not_responding"


async def test_setup_messages_need_a_booked_time() -> None:
    world = World()
    case = await _finished(world)
    with pytest.raises(ValidationError, match="Confirm a setup time first"):
        await world.engine.send_later(TENANT, case.id, "setup_confirmed", "text", None, by=USER)
    with pytest.raises(ValidationError, match="Confirm a setup time first"):
        await world.engine.send_later(TENANT, case.id, "setup_reminder", "text", None, by=USER)


# ---- C1 to C4: authorizations ---------------------------------------------------------------


def _approved(case: Case, **changes: object) -> Authorization:
    assert case.order_id is not None
    auth = Authorization(
        id=uuid4(),
        tenant_id=TENANT,
        case_id=case.id,
        order_id=case.order_id,
        kind="first",
        payer_id="SHP01",
        payer_name="Sample Health Plan",
        channel="portal",
        status="approved",
        created_at=NOW,
        updated_at=NOW,
        number="AV-0001",
        ends="2026-12-06",
    )
    return replace(auth, **changes)  # pyright: ignore[reportArgumentType]


def _only(auths: Sequence[Authorization], kind: str) -> Authorization:
    [found] = [auth for auth in auths if auth.kind == kind]
    return found


async def test_a_call_about_an_approved_authorization_opens_a_renewal() -> None:
    world = World()
    case = await _finished(world)
    first = _only(await world.authorizations.for_case(TENANT, case.id), "first")
    world.later(days=1)
    record = CallRecord(
        called_at=world.clock,
        contact="Pat at the payer",
        reference="REN-1",
        outcome="approved",
        number="AV-0002",
        ends="2027-12-06",
    )
    await world.engine.record_call(TENANT, case.id, record, by=USER)
    auths = await world.authorizations.for_case(TENANT, case.id)
    renewal = _only(auths, "renewal")
    assert (renewal.status, renewal.linked_to, renewal.number) == ("approved", first.id, "AV-0002")
    assert _only(auths, "first").status == "approved"


async def test_a_person_starts_a_renewal_and_logs_its_submission() -> None:
    world = World()
    case = await _finished(world)
    desk = AuthorizationDesk(world.store, world.engine, now=lambda: world.clock)
    view = await desk.start_renewal(TENANT, ACTOR, case.id)
    renewal = _only(view.authorizations, "renewal")
    assert renewal.status == "drafted" and not view.can_renew
    with pytest.raises(ConflictError, match="already open"):
        await world.engine.start_renewal(TENANT, case.id, by=USER)
    await world.engine.record_submission(
        TENANT, case.id, channel="portal", submitted_at=world.clock, reference="R-9", by=USER
    )
    auths = await world.authorizations.for_case(TENANT, case.id)
    assert _only(auths, "renewal").status == "submitted"


async def test_a_submission_on_a_pending_authorization_keeps_it_pending() -> None:
    world = World()
    case = await _finished(world)
    pending = _approved(case, kind="renewal", status="pending", created_at=world.clock)
    await world.auth_store.save(pending)
    await world.engine.record_submission(
        TENANT, case.id, channel="fax", submitted_at=world.clock, reference="R-1", by=USER
    )
    stored = next(
        a for a in await world.authorizations.for_case(TENANT, case.id) if a.id == pending.id
    )
    assert stored.status == "pending" and stored.reference == "R-1"
    record = CallRecord(
        called_at=world.clock, contact="Pat at the payer", reference="R-1", outcome="submitted"
    )
    await world.engine.record_call(TENANT, case.id, record, by=USER)
    stored = next(
        a for a in await world.authorizations.for_case(TENANT, case.id) if a.id == pending.id
    )
    assert stored.status == "pending"


async def test_a_blank_approval_keeps_the_orders_number_and_end_date() -> None:
    world = World()
    case = await _finished(world)
    assert case.order_id is not None
    order = world.store.orders[case.order_id]
    await world.engine._record_approval(case, order, "", "", by=USER)  # pyright: ignore[reportPrivateUsage]
    order = world.store.orders[case.order_id]
    assert (order.authorization_number, order.authorization_expires) == ("AV-0001", "2026-12-06")


async def test_closing_an_order_cancels_its_open_authorization_and_seals_the_note() -> None:
    world = World()
    case = await _no_reply_from_doctor(world, await world.one(PARTIAL))
    assert case.order_id is not None
    drafted = _approved(case, status="drafted", number="", ends="")
    await world.auth_store.save(drafted)
    case = await _settle(world, case, "close", note="Testa moved to another state")
    assert case.state == "closed"
    assert case.detail == CLOSED_WITH_NOTE
    assert "Testa" not in case.detail
    [auth] = await world.authorizations.for_case(TENANT, case.id)
    assert auth.status == "cancelled"
    [note] = await world.store.notes(TENANT, case_id=case.id)
    assert note.text == "Why the order was closed: Testa moved to another state"
    assert note.state == "closed"


async def test_rejecting_the_fax_cancels_the_orders_open_authorization() -> None:
    world = World()
    case = await _no_reply_from_doctor(world, await world.one(PARTIAL))
    assert case.order_id is not None
    await world.auth_store.save(_approved(case, status="submitted", ends=""))
    await world.desk.reject_fax(
        TENANT, Actor(USER, administrator=True), case.fax_id, reason="DUP", comment=""
    )
    assert world.case(case).state == "closed"
    [auth] = await world.authorizations.for_case(TENANT, case.id)
    assert auth.status == "cancelled"


def _row(**changes: object) -> ComplianceRow:
    row = ComplianceRow(
        kind="authorization",
        key="authorization:x:2026-12-06",
        case_id=uuid4(),
        order_id=uuid4(),
        order_number="ORD-1",
        patient="T.S.",
        codes=("E0601",),
        what="Prior authorization",
        reference="AV-1",
        due=NOW.date(),
        days_left=5,
    )
    return replace(row, **changes)  # pyright: ignore[reportArgumentType]


def test_the_pass_stops_asking_after_three_requests_or_long_overdue() -> None:
    assert may_ask_automatically(_row(), NOW, 3)
    assert not may_ask_automatically(_row(times_asked=AUTO_ASK_LIMIT), NOW, 3)
    assert may_ask_automatically(_row(times_asked=AUTO_ASK_LIMIT - 1), NOW, 3)
    assert not may_ask_automatically(_row(days_left=-61), NOW, 3)
    assert may_ask_automatically(_row(days_left=-60, kind="prescription"), NOW, 3)
    assert not may_ask_automatically(_row(last_sent=NOW - timedelta(days=1)), NOW, 3)


async def test_the_pass_asks_for_a_row_three_times_then_leaves_it_to_a_person() -> None:
    world = World()
    await _finished(world)
    world.set_settings(compliance_auto=True)
    desk = world.compliance()
    before = len(world.outbox.all("fax"))
    for _ in range(5):
        await desk.auto(TENANT)
        world.later(days=3)
    assert len(world.outbox.all("fax")) == before + AUTO_ASK_LIMIT
    monitor = await desk.monitor(TENANT)
    assert monitor.lists["authorization"][0].times_asked == AUTO_ASK_LIMIT


# ---- D7: two patients cannot be booked into one time -------------------------------------


async def test_confirming_a_time_another_patient_already_has_is_refused() -> None:
    world = World()
    case = await world.one(PARTIAL)
    starts = NOW + timedelta(days=3)
    other_case = uuid4()
    for case_id, status in ((other_case, "confirmed"), (case.id, "requested")):
        await world.store.add_appointment(
            Appointment(
                id=uuid4(),
                tenant_id=TENANT,
                case_id=case_id,
                kind="clinic",
                starts_at=starts,
                ends_at=starts + timedelta(hours=2),
                status=status,  # pyright: ignore[reportArgumentType]
                requested_at=NOW,
            )
        )
    world.store.cases[case.id] = replace(
        world.case(case), stage="schedule", state="needs_person", reason="confirm_setup_time"
    )
    item = NeedsYou(
        id=uuid4(),
        tenant_id=TENANT,
        case_id=case.id,
        reason="confirm_setup_time",
        sub="scheduling_assistant",
        stage="schedule",
        detail="The patient asked for a time.",
        choices=(CONFIRM_TIME, OTHER_TIME, Choice("close", "Close this case")),
        created_at=NOW,
    )
    await world.store.add_item(item)
    with pytest.raises(ValidationError, match="Another patient already has this setup time"):
        await world.engine.resolve(TENANT, item.id, Resolution(CONFIRM_TIME.key), by=USER)
    assert starts in world.store.slot_locks
    mine = [a for a in world.store.appointment_rows.values() if a.case_id == case.id]
    assert [a.status for a in mine] == ["requested"]
