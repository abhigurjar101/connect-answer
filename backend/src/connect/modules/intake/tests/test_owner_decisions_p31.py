"""Decision P31 (1 December 2026): the compliance status days as their own setting (W9),
a Same or Similar result a person recorded themselves (W15), and the patient stopping
future card charges from the link (W16, Intake's side; billing's side is in
`tests/unit/test_billing_card_on_file.py`). All data is invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from uuid import UUID

import pytest

from connect.modules.intake.api.checks_routes import CaseChecksModel
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.patient import PatientDesk
from connect.modules.intake.application.ports import Worker
from connect.modules.intake.domain.card_payments import CardArrangement, may_stop, stop_text
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.compliance import (
    ComplianceList,
    ComplianceRules,
    OrderFacts,
    check_rules,
    compliance_rows,
    row_status,
)
from connect.modules.intake.domain.order_checks import (
    ManualSameSimilar,
    manual_result,
    same_similar_json,
    same_similar_of,
)
from connect.modules.intake.domain.workflow import Settings, clean_settings
from connect.modules.intake.infrastructure.repository import settings_from_json, settings_json
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.modules.intake.tests.test_patient_card_payments import (
    DOB,
    _accepted,  # pyright: ignore[reportPrivateUsage]
    _desk,  # pyright: ignore[reportPrivateUsage]
    _registered,  # pyright: ignore[reportPrivateUsage]
    _world,  # pyright: ignore[reportPrivateUsage]
)
from connect.platform.audit import AuditRecord
from connect.platform.common.errors import PermissionDeniedError, ValidationError

SOON: dict[ComplianceList, int] = {
    "authorization": 30,
    "prescription": 60,
    "notes": 30,
    "usage": 30,
}

# ---- W9: Renewal due / Expiring days ---------------------------------------------------


def test_the_status_switches_at_the_clients_days_not_half_the_look_ahead() -> None:
    assert row_status("authorization", 14, 14) == "renewal_due"
    assert row_status("authorization", 15, 14) == "upcoming"
    assert row_status("prescription", 0, 14) == "expiring"
    assert row_status("notes", 14, 14) == "expiring"
    assert row_status("notes", -1, 14) == "overdue"
    assert row_status("usage", 3, 14) == "scheduled"
    assert row_status("authorization", 1, 1) == "renewal_due"
    assert row_status("authorization", 2, 1) == "upcoming"


def test_the_rows_use_the_setting_and_its_default_is_14() -> None:
    assert ComplianceRules(soon_days=SOON).due_days == 14 and Settings().compliance_due_days == 14
    today = date(2026, 12, 1)
    order = OrderFacts(
        case_id=UUID(int=1),
        order_id=UUID(int=2),
        order_number="ORD-1",
        patient_id=UUID(int=3),
        patient="T.S.",
        codes=("E0601",),
        made_on=date(2025, 1, 1),
        authorization_number="AV-1",
        authorization_ends=(today + timedelta(days=20)).isoformat(),
    )

    def status(due_days: int) -> str:
        rules = ComplianceRules(soon_days=SOON, due_days=due_days)
        lists = compliance_rows([order], rules, today, notes_seen={}, last_sent={})
        return lists["authorization"][0].status

    assert status(14) == "upcoming"  # under half the 30 days ahead, as before: not any more
    assert status(20) == "renewal_due"
    assert status(30) == "renewal_due"


def test_the_days_are_1_to_120_and_never_more_than_the_look_ahead() -> None:
    check_rules(ComplianceRules(soon_days=SOON, due_days=1))
    check_rules(ComplianceRules(soon_days=SOON, due_days=30))
    for bad in (0, 121):
        with pytest.raises(ValidationError, match="1 to 120"):
            check_rules(ComplianceRules(soon_days=SOON, due_days=bad))
    with pytest.raises(ValidationError, match="cannot be more than the 30 days ahead"):
        check_rules(ComplianceRules(soon_days=SOON, due_days=31))
    # The usage list is Scheduled, so its days ahead do not limit the setting.
    check_rules(ComplianceRules(soon_days={**SOON, "usage": 5}, due_days=14))
    with pytest.raises(ValidationError, match="Renewal due or Expiring"):
        clean_settings(replace(Settings(), compliance_due_days=200))
    clean_settings(replace(Settings(), compliance_due_days=30))


def test_an_edit_is_saved_and_clients_saved_before_get_the_default() -> None:
    edited = replace(Settings(), compliance_due_days=21)
    assert settings_from_json(settings_json(edited)).compliance_due_days == 21
    old = settings_json(Settings())
    del old["compliance_due_days"]
    assert settings_from_json(old).compliance_due_days == 14
    # A client that looks only 7 days ahead keeps valid settings: the default is lowered.
    old["compliance_soon_days"] = [7, 60, 30, 30]
    kept = settings_from_json(old)
    assert kept.compliance_due_days == 7
    clean_settings(kept)


async def test_the_monitor_reports_the_days() -> None:
    world = World()
    world.set_settings(compliance_due_days=10)
    monitor = await world.compliance().monitor(TENANT)
    assert monitor.due_days == 10


# ---- W15: a Same or Similar result a person recorded -----------------------------------


class Listed:
    async def who(self, tenant_id: UUID) -> list[Worker]:
        return [Worker(USER, "Sample Manager")]


class Audit:
    def __init__(self) -> None:
        self.entries: list[AuditRecord] = []

    async def record(self, entry: AuditRecord) -> None:
        self.entries.append(entry)


def _recording_desk(world: World, audit: Audit) -> IntakeDesk:
    return IntakeDesk(
        world.store,
        world.engine,
        files=world.files,
        now=lambda: world.clock,
        workers=Listed(),
        audit=audit,
    )


def _typed(world: World, *, found: bool = False, **changes: object) -> ManualSameSimilar:
    typed = ManualSameSimilar(
        source="phone",
        checked_at=world.clock - timedelta(hours=1),
        codes=("e0601", "E0562"),
        years=5,
        similar_found=found,
        found_hcpcs="E0601" if found else "",
        found_on="2024-03-05" if found else "",
        found_supplier="Other Sample Supply" if found else "",
        reference="REF-77",
        note="Rep Testa Sampleton read it out",
    )
    return replace(typed, **changes)  # pyright: ignore[reportArgumentType]


def test_a_recorded_result_is_checked_and_kept_like_an_automatic_one() -> None:
    world = World()
    now = world.clock
    with pytest.raises(ValidationError, match="where the result came from"):
        manual_result(_typed(world, source="fax"), now=now, by=USER, by_name="A", case_number="1")
    with pytest.raises(ValidationError, match="future"):
        manual_result(
            _typed(world, checked_at=now + timedelta(days=1)),
            now=now,
            by=USER,
            by_name="A",
            case_number="1",
        )
    with pytest.raises(ValidationError, match="HCPCS codes checked"):
        manual_result(_typed(world, codes=("cpap",)), now=now, by=USER, by_name="A", case_number="")
    with pytest.raises(ValidationError, match="years"):
        manual_result(_typed(world, years=0), now=now, by=USER, by_name="A", case_number="")
    with pytest.raises(ValidationError, match="supplier"):
        manual_result(
            _typed(world, found=True, found_supplier=""),
            now=now,
            by=USER,
            by_name="A",
            case_number="",
        )
    kept = manual_result(
        _typed(world, found=True), now=now, by=USER, by_name="Sample Manager", case_number="IN-1"
    )
    assert kept.codes == ("E0601", "E0562") and kept.source == "Phone with the payer"
    assert kept.detail == (
        "Phone with the payer: same or similar found: E0601, date of service 2024-03-05,"
        " Other Sample Supply."
    )
    assert kept.by_person and kept.recorded_by == "Sample Manager"
    assert same_similar_of(same_similar_json(kept)) == kept


async def test_a_clear_result_by_phone_settles_the_step_and_is_on_the_patients_file() -> None:
    world = World()
    world.engine._outside = replace(world.outside, same_similar=None)  # pyright: ignore[reportPrivateUsage]
    case = await world.one()
    assert (case.stage, case.reason) == ("same_similar", "not_connected")
    audit = Audit()
    after = await _recording_desk(world, audit).record_same_similar(
        TENANT, Actor(USER, administrator=False), case.id, _typed(world)
    )
    assert after.stage != "same_similar" and after.reason != "not_connected"
    settled = [
        item
        for item in world.store.needs.values()
        if item.case_id == case.id and item.stage == "same_similar"
    ]
    assert settled and all(
        (item.state, item.resolution, item.resolved_by) == ("resolved", "recorded", USER)
        for item in settled
    )
    kept = after.same_similar_check
    assert kept is not None and kept.recorded_by == "Sample Manager"
    assert kept.case_number == case.number and not kept.similar_found
    assert case.order_id is not None
    assert world.store.orders[case.order_id].same_similar == "Phone with the payer: none found."
    assert case.patient_id is not None
    [on_file] = await world.patients.same_similar(TENANT, case.patient_id)
    assert on_file == kept
    assert any("recorded by a person (Phone with the payer)" in line for line in world.said(case))
    # Shown as recorded by the person.
    view = CaseChecksModel.of(after)
    assert view.same_similar is not None and view.same_similar.recorded_by == "Sample Manager"
    # Audited without the patient's details or the note.
    [entry] = audit.entries
    assert entry.action == "intake.same_similar.recorded" and entry.target_id == str(case.id)
    assert dict(entry.detail) == {"source": "phone", "result": "clear", "codes": 2, "years": 5}
    flat = entry.detail_json().casefold()
    for secret in ("sampleton", "ref-77", "e0601", "1957"):
        assert secret not in flat


async def test_a_clear_result_settles_an_automatic_found_item() -> None:
    world = World()
    case = await world.one(CPAP_FAX.replace("ZZT0001234", "ZZT00012SS"))
    assert case.reason == "same_similar"
    after = await _recording_desk(world, Audit()).record_same_similar(
        TENANT, Actor(USER, administrator=False), case.id, _typed(world, source="portal")
    )
    assert after.stage != "same_similar"
    assert after.same_similar_check is not None
    assert after.same_similar_check.source == "A portal"


async def test_a_found_result_asks_a_person_like_an_automatic_one() -> None:
    world = World()
    world.engine._outside = replace(world.outside, same_similar=None)  # pyright: ignore[reportPrivateUsage]
    case = await world.one()
    after = await _recording_desk(world, Audit()).record_same_similar(
        TENANT, Actor(USER, administrator=False), case.id, _typed(world, found=True)
    )
    assert (after.stage, after.state, after.reason) == (
        "same_similar",
        "needs_person",
        "same_similar",
    )
    item = world.open_item(after)
    assert [choice.key for choice in item.choices] == ["proceed", "close"]
    assert "E0601" in item.detail and "process:ss:found" in after.marks


async def test_a_closed_order_or_one_without_an_order_cannot_take_a_result() -> None:
    world = World()
    case = await world.one()
    await world.store.save_case(replace(case, order_id=None))
    with pytest.raises(ValidationError, match="no order"):
        await world.engine.record_same_similar(
            TENANT,
            case.id,
            manual_result(_typed(world), now=world.clock, by=USER, by_name="", case_number=""),
            by=USER,
        )


# ---- W16: the patient stops future card charges ----------------------------------------


async def _active_plan(world: World, desk: PatientDesk) -> Case:
    case = await _registered(world)
    _page, journey = await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    accepted = _accepted(journey.payment.agreements, "plan")
    await desk.pay(TENANT, case.id, "register", birth_date=DOB, choice="plan", accepted=accepted)
    return case


async def test_the_patient_stops_future_charges_after_proving_who_they_are() -> None:
    world, kept = _world()
    desk = _desk(world)
    case = await _active_plan(world, desk)
    _page, journey = await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    arranged = journey.payment.arranged
    assert arranged is not None and may_stop(arranged)
    with pytest.raises(PermissionDeniedError, match="date of birth"):
        await desk.stop_charges(TENANT, case.id, "register", birth_date="01/01/1990")
    assert kept.kept[case.id].status == "active"
    _page, journey = await desk.stop_charges(TENANT, case.id, "register", birth_date=DOB)
    stopped = journey.payment.arranged
    assert stopped is not None and stopped.status == "stopped" and not may_stop(stopped)
    assert stopped.stop_reason == "Stopped by the patient"
    assert "The patient stopped future card charges on the link. Follow up." in world.said(case)
    with pytest.raises(ValidationError, match="no future card charges"):
        await desk.stop_charges(TENANT, case.id, "register", birth_date=DOB)


async def test_without_a_provider_that_keeps_cards_there_is_nothing_to_stop() -> None:
    world, _kept = _world(cards=False)
    case = await _registered(world)
    _page, journey = await _desk(world).verify(TENANT, case.id, "register", birth_date=DOB)
    assert journey.payment.arranged is None
    world.store.cards = None
    with pytest.raises(ValidationError, match="no future card charges"):
        await _desk(world).stop_charges(TENANT, case.id, "register", birth_date=DOB)


def test_the_confirmation_says_what_stops_without_clinical_words() -> None:
    plan = CardArrangement("plan", "active", False, "", last4="4242")
    rental = CardArrangement("full", "active", True, "", rental_status="active")
    both = CardArrangement("plan", "active", True, "", rental_status="active")
    assert may_stop(plan) and may_stop(rental) and may_stop(both)
    assert not may_stop(CardArrangement("after_setup", "active", False, ""))
    assert not may_stop(replace(plan, status="waiting_card"))
    assert "remaining balance" in stop_text(plan) and "card ending 4242" in stop_text(plan)
    assert "returning the equipment" in stop_text(rental)
    assert "returning the equipment and the remaining balance" in stop_text(both)
    for text in (stop_text(plan), stop_text(rental), stop_text(both)):
        for secret in ("cpap", "e0601", "apnea", "insurance", "medicare", "mask"):
            assert secret not in text.casefold()
