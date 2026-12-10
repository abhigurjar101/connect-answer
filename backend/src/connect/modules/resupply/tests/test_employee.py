"""The resupply AI employee with the records in memory: it changes nothing for an
organization without it; Shadow, Suggest and Automatic; outbound off until switched on and
confirmed; the contact permission's "why allowed"; hand-offs; one reorder per patient,
period and items; the events Connect Intelligence learns from; the confirmation questions
as versioned rule sets; and the funnel. All names are invented."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest

from connect.modules.resupply.application.employee import ResupplyEmployee
from connect.modules.resupply.application.ports import ContactState, OriginalOrder
from connect.modules.resupply.application.service import ProgramDraft, ResupplyService
from connect.modules.resupply.domain.cycles import Confirmation
from connect.modules.resupply.domain.employee import (
    APPROVAL,
    DUPLICATE,
    HANDOFF,
    EmployeeSettings,
    channels_of,
    check_settings,
    order_key,
    period_of,
)
from connect.modules.resupply.domain.employee_questionnaire import (
    clean_questionnaire,
    starter_body,
)
from connect.modules.resupply.domain.programs import ProgramItem
from connect.modules.resupply.tests.employee_fakes import (
    FixedPermission,
    HandOffs,
    KeptAudit,
    KeptEvents,
    MemoryEmployeeStore,
    MemoryQuestionnaires,
    Switch,
)
from connect.modules.resupply.tests.fakes import (
    FixedBranches,
    FixedCoverage,
    FixedSchedules,
    GoneEquipment,
    KnownContacts,
    MemoryOrders,
    MemoryQuestionStore,
    MemoryResupplyStore,
    RaisedItems,
    SentAsks,
)
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
CONTACT = UUID("55555555-5555-4555-8555-555555555555")
ORDER = UUID("66666666-6666-4666-8666-666666666666")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
TODAY = date(2026, 11, 26)
CUSHION = ProgramItem(code="A7032", label="Mask cushion", every_days=30, quantity=2, max_quantity=2)
FILTER = ProgramItem(code="A7038", label="Filter", every_days=30, quantity=2, max_quantity=4)
TEXT_OK = "agreed to texts on 2026-01-02 (care coordination)"


class Rig:
    def __init__(self, *, on: bool = True) -> None:
        self.clock = NOW
        self.store = MemoryResupplyStore()
        self.orders = MemoryOrders()
        self.orders.originals[ORDER] = OriginalOrder(
            id=ORDER, contact_id=CONTACT, codes=frozenset({"E0601"})
        )
        self.asks = SentAsks()
        self.items = RaisedItems()
        self.questions = MemoryQuestionStore()
        self.employee_store = MemoryEmployeeStore()
        self.permission = FixedPermission({"text": TEXT_OK})
        self.handoffs = HandOffs()
        self.events = KeptEvents()
        self.audit = KeptAudit()
        self.rules = MemoryQuestionnaires()
        self.switch = Switch(on)
        self.employee = ResupplyEmployee(
            self.employee_store,
            switch=self.switch,
            permission=self.permission,
            handoff=self.handoffs,
            events=self.events,
            questionnaires=self.rules,
            questions=self.questions,
            audit=self.audit,
            now=lambda: self.clock,
        )
        self.service = ResupplyService(
            self.store,
            contacts=KnownContacts({CONTACT: ContactState(found=True)}),
            orders=self.orders,
            coverage=FixedCoverage(),
            schedules=FixedSchedules(),
            equipment=GoneEquipment(),
            branches=FixedBranches(),
            outreach=self.asks,
            queue=self.items,
            questions=self.questions,
            employee=self.employee,
            now=lambda: self.clock,
        )

    async def enrolled(self, name: str = "Sleep supplies") -> UUID:
        self.orders.deliveries[(CONTACT, "A7032")] = TODAY - timedelta(days=28)
        self.orders.deliveries[(CONTACT, "A7038")] = TODAY - timedelta(days=29)
        program = await self.service.add_program(
            TENANT, USER, ProgramDraft(name=name, items=(CUSHION, FILTER))
        )
        enrolment = await self.service.enrol(
            TENANT, USER, program_id=program.id, contact_id=CONTACT, order_id=ORDER
        )
        return enrolment.id

    async def level(self, autonomy: str, *, outbound: bool = True) -> None:
        await self.employee.save_settings(
            TENANT,
            by=USER,
            autonomy=autonomy,  # type: ignore[arg-type]
            channels=("text", "email"),
            handoff_role="resupply desk",
        )
        if outbound:
            await self.employee.switch_outbound(TENANT, on=True, confirmed=True, by=USER)

    async def cycle_of(self, enrolment_id: UUID):  # type: ignore[no-untyped-def]
        (cycle,), _ = await self.service.cycles(TENANT, enrolment_id=enrolment_id)
        return cycle


# ---- the domain -----------------------------------------------------------------------------


def test_the_order_key_is_the_patient_the_month_and_the_items() -> None:
    one = order_key(TENANT, CONTACT, "2026-11", ["A7038", "a7032"])
    assert one == order_key(TENANT, CONTACT, "2026-11", ["A7032", "A7038"])
    assert one != order_key(TENANT, CONTACT, "2026-12", ["A7032", "A7038"])
    assert one != order_key(TENANT, CONTACT, "2026-11", ["A7032"])
    assert period_of(date(2026, 3, 9)) == "2026-03"


def test_settings_are_checked_and_start_in_shadow_with_outbound_off() -> None:
    fresh = EmployeeSettings(tenant_id=TENANT)
    assert fresh.autonomy == "shadow" and not fresh.outbound_on and not fresh.sends
    with pytest.raises(ValidationError, match="channel"):
        channels_of([])
    with pytest.raises(ValidationError, match="not a channel"):
        channels_of(["fax"])
    with pytest.raises(ValidationError, match="not a level"):
        check_settings(EmployeeSettings(tenant_id=TENANT, autonomy="bold"))  # type: ignore[arg-type]


def test_the_starter_questions_need_review_and_are_valid() -> None:
    body = clean_questionnaire(starter_body())
    assert body["needs_review"] is True
    assert [q["key"] for q in body["questions"]] == [
        "still_using",
        "usage",
        "need_items",
        "address_changed",
    ]
    with pytest.raises(ValidationError):
        clean_questionnaire({"title": "x", "questions": []})
    with pytest.raises(ValidationError, match="has no"):
        clean_questionnaire({**starter_body(), "price": 1})


# ---- an organization without the employee -------------------------------------------------


async def test_without_the_employee_resupply_works_as_before() -> None:
    rig = Rig(on=False)
    enrolment_id = await rig.enrolled()
    assert await rig.service.run(TENANT) == 1
    cycle = await rig.cycle_of(enrolment_id)
    assert cycle.status == "asking" and rig.asks.asked == [(cycle.id, 1)]
    assert rig.asks.channels == [""]
    assert rig.employee_store.kept_attempts == {} and rig.employee_store.kept_activity == {}
    assert rig.events.sent == [] and rig.permission.asked == []


# ---- Shadow, outbound off, Automatic, Suggest -----------------------------------------------


async def test_shadow_works_out_the_ask_and_sends_nothing() -> None:
    rig = Rig()
    enrolment_id = await rig.enrolled()
    await rig.service.run(TENANT)
    cycle = await rig.cycle_of(enrolment_id)
    assert cycle.status == "open" and cycle.attempts == 0 and rig.asks.asked == []
    (attempt,) = rig.employee_store.kept_attempts.values()
    assert (attempt.state, attempt.channel, attempt.why) == ("shadow", "text", TEXT_OK)
    assert rig.events.kinds() == ["due"]
    # A second pass keeps the one attempt and sends nothing.
    await rig.service.run(TENANT)
    assert len(rig.employee_store.kept_attempts) == 1 and rig.asks.asked == []


async def test_outbound_off_sends_nothing_at_any_level() -> None:
    rig = Rig()
    await rig.level("automatic", outbound=False)
    await rig.enrolled()
    await rig.service.run(TENANT)
    (attempt,) = rig.employee_store.kept_attempts.values()
    assert attempt.state == "shadow" and attempt.note == "outbound is off"
    assert rig.asks.asked == []


async def test_switching_outbound_on_needs_the_review_confirmed_and_is_audited() -> None:
    rig = Rig()
    with pytest.raises(ValidationError, match="review"):
        await rig.employee.switch_outbound(TENANT, on=True, confirmed=False, by=USER)
    done = await rig.employee.switch_outbound(TENANT, on=True, confirmed=True, by=USER)
    assert done.outbound_on and done.outbound_by == USER and done.outbound_at == NOW
    assert rig.audit.rows[-1].action == "resupply.employee.outbound.on"
    off = await rig.employee.switch_outbound(TENANT, on=False, confirmed=False, by=USER)
    assert not off.outbound_on and rig.audit.rows[-1].action == "resupply.employee.outbound.off"


async def test_automatic_asks_on_the_first_allowed_channel_and_keeps_why() -> None:
    rig = Rig()
    rig.permission.allowed = {"email": "agreed to email (care coordination)"}
    await rig.level("automatic")
    enrolment_id = await rig.enrolled()
    await rig.service.run(TENANT)
    cycle = await rig.cycle_of(enrolment_id)
    assert cycle.status == "asking" and rig.asks.channels == ["email"]
    (attempt,) = rig.employee_store.kept_attempts.values()
    assert attempt.state == "sent" and attempt.channel == "email"
    assert attempt.why == "agreed to email (care coordination)"
    assert attempt.consent_event_id == rig.permission.consent
    assert rig.events.kinds() == ["due", "contacted"]
    payload = rig.events.sent[1][1]
    assert payload["record_id"] == str(cycle.id) and payload["code"] == "email"
    assert "contact_id" not in payload


async def test_no_allowed_channel_hands_off_once_and_asks_when_allowed() -> None:
    rig = Rig()
    rig.permission.allowed = {}
    await rig.level("automatic")
    enrolment_id = await rig.enrolled()
    await rig.service.run(TENANT)
    await rig.service.run(TENANT)
    (attempt,) = rig.employee_store.kept_attempts.values()
    assert attempt.state == "blocked" and "no consent to text" in attempt.why
    assert rig.handoffs.kinds() == [HANDOFF]
    assert rig.handoffs.raised[0][3] == "resupply desk"
    assert rig.asks.asked == []
    # The patient agrees to texts: the next pass asks.
    rig.permission.allowed = {"text": TEXT_OK}
    await rig.service.run(TENANT)
    cycle = await rig.cycle_of(enrolment_id)
    assert cycle.status == "asking" and rig.asks.channels == ["text"]


async def test_voice_without_a_voice_line_is_a_persons_call() -> None:
    rig = Rig()
    rig.permission.allowed = {"voice": "agreed to calls"}
    await rig.employee.save_settings(
        TENANT, by=USER, autonomy="automatic", channels=("voice",), handoff_role=""
    )
    await rig.employee.switch_outbound(TENANT, on=True, confirmed=True, by=USER)
    await rig.enrolled()
    await rig.service.run(TENANT)
    (attempt,) = rig.employee_store.kept_attempts.values()
    assert attempt.state == "blocked" and "voice line" in attempt.why
    assert rig.asks.asked == []


async def test_suggest_waits_for_a_person_who_approves() -> None:
    rig = Rig()
    await rig.level("suggest")
    enrolment_id = await rig.enrolled()
    await rig.service.run(TENANT)
    await rig.service.run(TENANT)
    (attempt,) = rig.employee_store.kept_attempts.values()
    assert attempt.state == "waiting_approval" and rig.asks.asked == []
    assert rig.handoffs.kinds() == [APPROVAL]
    sent = await rig.employee.approve(TENANT, attempt.id, by=USER, resupply=rig.service)
    assert sent.state == "sent" and sent.decided_by == USER and sent.number == 1
    cycle = await rig.cycle_of(enrolment_id)
    assert cycle.status == "asking" and rig.asks.channels == ["text"]
    assert "contacted" in rig.employee_store.kinds(cycle.id)
    with pytest.raises(ConflictError, match="waiting"):
        await rig.employee.approve(TENANT, attempt.id, by=USER, resupply=rig.service)


async def test_approving_asks_the_contact_permission_again() -> None:
    rig = Rig()
    await rig.level("suggest")
    await rig.enrolled()
    await rig.service.run(TENANT)
    (attempt,) = rig.employee_store.kept_attempts.values()
    rig.permission.allowed = {}
    done = await rig.employee.approve(TENANT, attempt.id, by=USER, resupply=rig.service)
    assert done.state == "blocked" and rig.asks.asked == []


async def test_a_person_can_turn_an_ask_down() -> None:
    rig = Rig()
    await rig.level("suggest")
    await rig.enrolled()
    await rig.service.run(TENANT)
    (attempt,) = rig.employee_store.kept_attempts.values()
    done = await rig.employee.reject(TENANT, attempt.id, by=USER, note="calling them myself")
    assert done.state == "rejected" and done.note == "calling them myself"
    await rig.service.run(TENANT)
    assert rig.asks.asked == [] and len(rig.employee_store.kept_attempts) == 1


# ---- what happens on the cycle -------------------------------------------------------------


async def test_confirmed_ordered_and_declined_are_noted_and_sent() -> None:
    rig = Rig()
    await rig.level("automatic")
    enrolment_id = await rig.enrolled()
    await rig.service.run(TENANT)
    cycle = await rig.cycle_of(enrolment_id)
    done = await rig.service.confirm(
        TENANT, cycle.id, Confirmation("person", (("A7032", 2),)), by=USER
    )
    assert done.status == "ordered" and len(rig.orders.made) == 1
    assert rig.employee_store.kinds(cycle.id) == ["confirmed", "contacted", "due", "ordered"]
    assert rig.events.kinds() == ["due", "contacted", "confirmed"]


async def test_a_decline_and_no_answer_are_sent_to_intelligence() -> None:
    rig = Rig()
    await rig.level("automatic")
    first = await rig.enrolled("Sleep supplies")
    await rig.service.run(TENANT)
    cycle = await rig.cycle_of(first)
    await rig.service.decline(TENANT, cycle.id, by=USER)
    assert "declined" in rig.events.kinds()

    other = Rig()
    await other.level("automatic")
    enrolment_id = await other.enrolled()
    await other.service.run(TENANT)
    for _ in range(3):
        other.clock += timedelta(days=3)
        await other.service.run(TENANT)
    cycle = await other.cycle_of(enrolment_id)
    assert cycle.status == "escalated"
    assert "no_answer" in other.events.kinds()


async def test_one_reorder_per_patient_period_and_items() -> None:
    rig = Rig()
    await rig.level("automatic")
    first = await rig.enrolled("Sleep supplies")
    second = await rig.enrolled("Sleep supplies again")
    await rig.service.run(TENANT)
    one, two = await rig.cycle_of(first), await rig.cycle_of(second)
    quantities = (("A7032", 2), ("A7038", 2))
    made = await rig.service.confirm(TENANT, one.id, Confirmation("person", quantities), by=USER)
    assert made.status == "ordered"
    held = await rig.service.confirm(TENANT, two.id, Confirmation("person", quantities), by=USER)
    assert held.status == "confirmed" and held.order_id is None
    assert len(rig.orders.made) == 1
    assert rig.handoffs.kinds() == [DUPLICATE]
    assert "duplicate" in rig.employee_store.kinds(two.id)
    # Trying again makes nothing and tells nobody twice.
    await rig.service.confirm(TENANT, two.id, Confirmation("person", quantities), by=USER)
    assert len(rig.orders.made) == 1 and rig.handoffs.kinds() == [DUPLICATE]


# ---- the confirmation questions --------------------------------------------------------------


async def test_the_starter_questions_are_drafted_and_asked_only_once_approved() -> None:
    rig = Rig()
    (starter,) = await rig.employee.questionnaires(TENANT)
    assert starter.state == "draft" and starter.body["needs_review"] is True
    await rig.employee.questionnaires(TENANT)
    assert len(rig.rules.found) == 1
    await rig.enrolled()
    await rig.service.run(TENANT)
    assert rig.questions.sets == {}
    approved = await rig.employee.approve_questionnaire(TENANT, starter.id, by=USER)
    assert approved.state == "approved" and approved.body["needs_review"] is False
    (asked,) = rig.questions.sets.values()
    assert asked.questions[0].key == "still_using"
    settings = await rig.employee.settings(TENANT)
    assert settings.questionnaire_set_id == asked.id
    assert settings.questionnaire_version == approved.version


async def test_the_funnel_counts_each_cycle_once() -> None:
    rig = Rig()
    await rig.level("automatic")
    enrolment_id = await rig.enrolled()
    await rig.service.run(TENANT)
    cycle = await rig.cycle_of(enrolment_id)
    await rig.service.confirm(TENANT, cycle.id, Confirmation("person", (("A7032", 1),)), by=USER)
    found = await rig.employee.funnel(TENANT, 30)
    assert (found.due, found.contacted, found.confirmed, found.ordered) == (1, 1, 1, 1)
    assert found.contact_rate == 1.0 and found.order_rate == 1.0
    with pytest.raises(ValidationError):
        await rig.employee.funnel(TENANT, 0)
