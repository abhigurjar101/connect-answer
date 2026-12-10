"""Intake accuracy (master prompt v4, workstream 7) and the per-channel send permission at
Suggest (approved safety change 3). Synthetic data only."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.domain.accuracy import (
    AccuracySettings,
    BenefitsSeen,
    FaxLine,
    OpenWork,
    PatientReading,
    accuracy_json,
    accuracy_of,
    attempts,
    benefit_conflicts,
    changed_keys,
    clean_accuracy,
    fax_check,
    legacy,
    new_organization,
    patient_mismatch,
    preview,
    waits_for_person,
    with_send,
)
from connect.modules.intake.domain.order_checks import (
    Enrollment,
    NpiKnown,
    RxResult,
    Seen,
    check_npi,
    rx_json,
    rx_of,
)
from connect.modules.intake.domain.rules import (
    Facts,
    Observed,
    Requirement,
    clean_requirement,
    judge,
    tree_of,
)
from connect.modules.intake.domain.workflow import may
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.common.errors import ValidationError

NPI = "1234567893"


class MemoryAccuracy:
    def __init__(self, settings: AccuracySettings | None = None) -> None:
        self.kept: dict[UUID, AccuracySettings] = {}
        if settings is not None:
            self.kept[TENANT] = settings

    async def get(self, tenant_id: UUID) -> AccuracySettings | None:
        return self.kept.get(tenant_id)

    async def save(
        self, tenant_id: UUID, settings: AccuracySettings, *, at: datetime, by: UUID | None
    ) -> None:
        self.kept[tenant_id] = replace(settings, saved=True, updated_at=at, updated_by=by)


# ---- the switches ---------------------------------------------------------------------


def test_existing_organizations_keep_todays_behavior_and_new_ones_start_safe() -> None:
    today = legacy()
    assert today.send_allowed == {"doctor_fax", "patient_text", "patient_email", "patient_call"}
    assert not (today.wrong_patient_stop or today.delivery_review or today.fax_checks)
    assert today.conflicting_benefits == "warn"
    fresh = new_organization()
    assert fresh.send_allowed == frozenset()
    assert fresh.wrong_patient_stop and fresh.delivery_review and fresh.fax_checks
    assert fresh.internal_npi_no_fax and fresh.conflicting_benefits == "warn"


def test_saved_switches_read_back_and_unknown_keys_keep_todays_behavior() -> None:
    saved = with_send(new_organization(), "patient_text", True)
    back = accuracy_of(accuracy_json(saved))
    assert back.send_allowed == {"patient_text"} and back.wrong_patient_stop
    assert accuracy_of({}).send_allowed == legacy().send_allowed
    assert changed_keys(legacy(), saved)
    with pytest.raises(ValidationError):
        clean_accuracy(replace(legacy(), unknown_after_hours=0))


def test_send_permission_only_changes_suggest() -> None:
    off = new_organization()
    assert waits_for_person("suggest", "doctor_fax", off)
    assert not waits_for_person("automatic", "doctor_fax", off)
    assert not waits_for_person("suggest", "doctor_fax", legacy())
    # Calls already wait for a person at Suggest.
    assert not waits_for_person("suggest", "patient_call", off)
    assert may("suggest", "doctor_request") == "act"  # today's semantics unchanged


def test_preview_counts_what_would_change() -> None:
    work = [
        OpenWork(uuid4(), "A-1", "suggest", waiting_on_doctor=True),
        OpenWork(uuid4(), "A-2", "automatic", waiting_on_doctor=True),
        OpenWork(uuid4(), "A-3", "suggest", patient_sends_ahead=("text",), patient_conflict=True),
    ]
    lines = {line.key: line for line in preview(legacy(), new_organization(), work)}
    assert lines["doctor_fax"].count == 1 and lines["doctor_fax"].numbers == ("A-1",)
    assert "wait for a person" in lines["doctor_fax"].words
    assert lines["patient_text"].count == 1
    assert lines["wrong_patient_stop"].count == 1
    assert "would now stop" in lines["wrong_patient_stop"].words


def test_conflicting_benefits_are_named_and_unknown_is_not_a_conflict() -> None:
    seen = BenefitsSeen(active=True, covered=True, in_network=True)
    assert benefit_conflicts(seen, {"eligibility.covered": "unknown"}) == ()
    found = benefit_conflicts(
        seen,
        {
            "eligibility.covered": "no",
            "eligibility.right_payer": "no",
            "eligibility.identity_matches": "no",
        },
    )
    assert len(found) == 3
    assert benefit_conflicts(
        BenefitsSeen(
            active=True, deductible_remaining_cents=500, out_of_pocket_remaining_cents=100
        ),
        {},
    )


def test_wrong_patient_across_documents() -> None:
    same = [
        PatientReading("patient_last_name", "Sample", "prescription", 1),
        PatientReading("patient_last_name", "SAMPLE", "notes", 3),
        PatientReading("patient_dob", "01/02/1950", "prescription", 1),
        PatientReading("patient_dob", "1950-01-02", "notes", 3),
    ]
    assert patient_mismatch(same) == ()
    mixed = [*same, PatientReading("patient_last_name", "Other", "notes", 4)]
    assert "last name differs" in patient_mismatch(mixed)[0]
    assert patient_mismatch(same, ("Pat", "Elsewise", "1950-01-02"))


def test_fax_check_blocks_empty_comment_and_wrong_recipient() -> None:
    good = [FaxLine("rx:npi", "Rx: NPI", "A standard written order must show the NPI.")]
    assert fax_check(
        good, fax_number="555-010-0000", on_file_fax="5550100000", doctor_known=True
    ).ok
    empty = fax_check(
        [FaxLine("x", "Clinical notes", "  ")],
        fax_number="5550100000",
        on_file_fax="",
        doctor_known=False,
    )
    assert "no comment" in empty.problems[0]
    wrong = fax_check(good, fax_number="5550109999", on_file_fax="5550100000", doctor_known=True)
    assert "not the one on file" in wrong.problems[0]


def test_attempts_words() -> None:
    assert attempts(0, 2).words == "Not sent yet (up to 3 attempts)"
    assert attempts(2, 2).words == "Attempt 2 of 3"
    assert attempts(1, 2, cancelled=True).words == "Attempt 1 of 3, the rest cancelled"
    assert attempts(3, 2).used_up


# ---- NPI reasons beside today's outcomes ------------------------------------------------


def test_npi_reasons_keep_todays_status() -> None:
    missing = check_npi(None, "", Enrollment(False), NpiKnown(elsewhere=NPI))
    assert (missing.status, missing.reason) == ("missing", "registry_only")
    assert check_npi(None, "", Enrollment(False)).reason == "missing_on_document"
    read = Seen(NPI)
    assert check_npi(read, "", Enrollment(False), NpiKnown(in_list=False)).reason == (
        "not_in_physician_list"
    )
    ambiguous = check_npi(read, "", Enrollment(False), NpiKnown(in_list=True, ambiguous=True))
    assert (ambiguous.status, ambiguous.reason, ambiguous.internal) == (
        "ok",
        "ambiguous_identity",
        True,
    )
    pending = check_npi(read, "", Enrollment(False), NpiKnown(in_list=True, pending_approval=True))
    assert pending.reason == "internal_approval_pending"
    unsure = check_npi(Seen(NPI, confidence="low"), "", Enrollment(False))
    assert (unsure.status, unsure.reason) == ("ok", "uncertain_read")
    assert check_npi(Seen("1234567890"), "", Enrollment(False)).reason == "invalid_check_digit"
    assert check_npi(read, "", Enrollment(True, enrolled=False)).reason == "not_enrolled"
    assert check_npi(read, "", Enrollment(False), NpiKnown(in_list=True)).reason == "ok"
    # The reason is kept with the run and read back; runs kept before have none.
    kept = rx_of(rx_json(RxResult((ambiguous,))))
    assert kept is not None and kept.items[0].reason == "ambiguous_identity"


# ---- the evidence scope ---------------------------------------------------------------


def test_evidence_scope_limits_which_documents_satisfy_a_requirement() -> None:
    npi = Requirement(
        "field", "physician_npi", "NPI on the prescription", evidence=("prescription",)
    )

    def facts(documents: frozenset[str]) -> Facts:
        return Facts(
            frozenset(),
            frozenset({"physician_npi"}),
            frozenset(),
            "",
            "",
            {"physician_npi": Observed(NPI, "high", documents)},
        )

    assert judge(npi, facts(frozenset({"prescription"})))[0] == "pass"
    assert judge(npi, facts(frozenset({"clinical_notes"})))[0] == "fail"
    # Typed by a person, or known from a registry: on no page, so a person shows the page.
    assert judge(npi, facts(frozenset()))[0] == "needs_review"
    # Without a scope, any document satisfies it, as before.
    assert judge(replace(npi, evidence=()), facts(frozenset({"clinical_notes"})))[0] == "pass"
    # The scope is kept in the rule body and refused on kinds it cannot limit.
    body = {
        "requirements": [
            {
                **{"kind": "field", "key": "physician_npi"},
                "label": "NPI",
                "evidence": ["prescription"],
            }
        ]
    }
    assert tree_of(body).children[0].evidence == ("prescription",)  # type: ignore[union-attr]
    with pytest.raises(ValidationError):
        clean_requirement(Requirement("document", "prescription", "Rx", evidence=("prescription",)))
    with pytest.raises(ValidationError):
        clean_requirement(replace(npi, evidence=("not_a_kind",)))


# ---- the engine -----------------------------------------------------------------------


async def test_a_new_organization_gets_the_new_defaults_when_it_hires_intake() -> None:
    world = World()
    world.engine.accuracy = MemoryAccuracy()
    del world.store.agents[TENANT]
    await world.desk.hire(TENANT, Actor(USER, administrator=True))
    kept = await world.engine.accuracy.get(TENANT)
    assert kept is not None and kept.send_allowed == frozenset() and kept.saved


async def test_at_suggest_a_doctor_fax_waits_for_a_person_when_its_permission_is_off() -> None:
    world = World(level="suggest")
    world.engine.accuracy = MemoryAccuracy(replace(legacy(), send_allowed=frozenset()))
    case = await world.one(CPAP_FAX.split("\f")[0])
    assert (case.state, case.reason) == ("needs_person", "approve_step"), case.detail
    assert "send permission" in case.detail
    assert world.outbox.all("fax") == []


async def test_at_suggest_a_doctor_fax_goes_when_its_permission_is_on() -> None:
    world = World(level="suggest")
    world.engine.accuracy = MemoryAccuracy(legacy())
    case = await world.one(CPAP_FAX.split("\f")[0])
    assert (case.stage, case.waiting_for) == ("documents", "doctor"), case.detail
    assert len(world.outbox.all("fax")) == 1


async def test_a_failed_delivery_goes_to_a_person_before_the_next_attempt() -> None:
    world = World()
    world.engine.accuracy = MemoryAccuracy(replace(legacy(), delivery_review=True))
    case = await world.one(CPAP_FAX.split("\f")[0])
    assert case.waiting_for == "doctor", case.detail
    sent = [m for m in await world.store.messages(TENANT, case.id) if m.audience == "doctor"]
    assert sent
    await world.store.save_message(replace(sent[0], status="failed"))
    assert await world.engine.delivery_reports(TENANT) == 1
    # Raised once only.
    assert await world.engine.delivery_reports(TENANT) == 0
    items = [i for i in await world.store.items(TENANT, case_id=case.id) if i.state == "open"]
    assert [i.reason for i in items] == ["delivery_failed"]
    held = await world.store.get_case(TENANT, case.id)
    assert held is not None and any(m.startswith("held:doctor:") for m in held.marks)


async def test_delivery_review_off_changes_nothing() -> None:
    world = World()
    world.engine.accuracy = MemoryAccuracy(legacy())
    case = await world.one(CPAP_FAX.split("\f")[0])
    sent = [m for m in await world.store.messages(TENANT, case.id) if m.audience == "doctor"]
    await world.store.save_message(replace(sent[0], status="failed"))
    assert await world.engine.delivery_reports(TENANT) == 0


async def test_cancelling_the_remaining_attempts_needs_a_reason() -> None:
    world = World()
    world.engine.accuracy = MemoryAccuracy(legacy())
    case = await world.one(CPAP_FAX.split("\f")[0])
    with pytest.raises(ValidationError):
        await world.engine.cancel_attempts(TENANT, case.id, "doctor", " ", by=USER)
    after = await world.engine.cancel_attempts(
        TENANT, case.id, "doctor", "The practice asked us to stop.", by=USER
    )
    assert "attempts_cancelled:doctor" in after.marks
    await world.engine.run_due(TENANT)
    moved = await world.store.get_case(TENANT, case.id)
    assert moved is not None
    assert (moved.state, moved.reason) == ("needs_person", "doctor_not_responding")


class Audit:
    def __init__(self) -> None:
        self.entries: list[object] = []

    async def record(self, entry: object) -> None:
        self.entries.append(entry)


async def test_switching_shows_a_preview_and_is_audited_and_only_for_administrators() -> None:
    from connect.modules.intake.application.accuracy import AccuracyDesk
    from connect.platform.common.errors import PermissionDeniedError

    world = World(level="suggest")
    kept = MemoryAccuracy()
    world.engine.accuracy = kept
    await world.one(CPAP_FAX.split("\f")[0])
    audit = Audit()
    desk = AccuracyDesk(world.store, world.engine, kept, audit=audit)  # type: ignore[arg-type]
    assert (await desk.view(TENANT)).origin == "today"
    off = replace(legacy(), send_allowed=frozenset({"patient_text", "patient_email"}))
    lines = await desk.preview(TENANT, off)
    assert [(line.key, line.count) for line in lines] == [("doctor_fax", 1)]
    with pytest.raises(PermissionDeniedError):
        await desk.save(TENANT, Actor(USER, administrator=False), off, now=world.clock)
    view, _ = await desk.save(TENANT, Actor(USER, administrator=True), off, now=world.clock)
    assert view.origin == "saved" and not view.settings.allows("doctor_fax")
    assert len(audit.entries) == 1
    panel = await desk.case(TENANT, (await world.store.work_cases(TENANT, finished_limit=0))[0].id)
    assert panel.doctor_attempts is not None and panel.doctor_attempts.done == 1


# ---- wave 3 (C0216): a payer best guess below certainty goes to a person ---------------


def _near_payers(world: World) -> None:
    from connect.modules.intake.domain.rules import Payer

    world.payer_list = [
        Payer("SHP01", "Sample Health Plan Network", route="availity"),
        Payer("DEMO2", "Demo Medicare Advantage", route="portal", medicare=True),
    ]


async def test_a_payer_matched_below_certainty_goes_to_a_person_when_switched_on() -> None:
    world = World()
    _near_payers(world)
    world.engine.accuracy = MemoryAccuracy(replace(legacy(), payer_guess_review=True))
    case = await world.one(CPAP_FAX.split("\f")[0])
    step = case.step("order")
    assert step is not None and step.level == "medium", case.detail
    assert "a person confirms it" in step.reason


async def test_payer_guess_review_off_changes_nothing() -> None:
    world = World()
    _near_payers(world)
    world.engine.accuracy = MemoryAccuracy(legacy())
    case = await world.one(CPAP_FAX.split("\f")[0])
    step = case.step("order")
    assert step is None or "a person confirms it" not in step.reason


async def test_an_exact_payer_name_is_not_sent_to_a_person() -> None:
    world = World()
    world.engine.accuracy = MemoryAccuracy(replace(legacy(), payer_guess_review=True))
    case = await world.one(CPAP_FAX.split("\f")[0])
    step = case.step("order")
    assert step is None or "a person confirms it" not in step.reason
