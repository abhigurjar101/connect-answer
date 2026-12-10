"""The fixed checks beside the rule sets (wireframe page 6): the Rx validity checklist, rule
sets limited to order types (the matrix), "Re-run checks", and the Same or Similar result
kept with its source and on the patient's file. All data is invented."""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import pytest

from connect.integrations.ports import NpiRecord, OrderingEnrollment, OutsideSystemError
from connect.modules.intake.api.checks_routes import CaseChecksModel
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.domain.order_checks import (
    Enrollment,
    RxItem,
    RxResult,
    Seen,
    check_length_of_need,
    check_npi,
    check_patient,
    check_signature_date,
    on_file,
    run_json,
    run_of,
    same_similar_json,
    same_similar_of,
    with_result,
)
from connect.modules.intake.domain.orders import OrderItem
from connect.modules.intake.domain.rules import (
    Facts,
    Group,
    Requirement,
    RuleSet,
    for_code,
    qualify,
    rules_for,
    validate_requirements,
)
from connect.modules.intake.tests.fakes import CPAP_FAX, RULES_CPAP, TENANT, USER, World
from connect.platform.common.errors import ConflictError, ValidationError

ACTOR = Actor(USER, administrator=False)
NPI = "1999999984"
"""A made-up NPI with a right check digit."""
WITHOUT_RX = CPAP_FAX.replace("Signature: Pat Exampleson   Length of need: 99\n", "")
MEDICARE = CPAP_FAX.replace("Sample Health Plan", "Demo Medicare Advantage")


class Enrolled:
    def __init__(self, enrolled: bool = True, *, fail: bool = False) -> None:
        self.enrolled = enrolled
        self.fail = fail
        self.asked: list[str] = []

    def ordering(self, npi: str) -> OrderingEnrollment:
        self.asked.append(npi)
        if self.fail:
            raise OutsideSystemError("down")
        return OrderingEnrollment(npi, self.enrolled, "Pat", "Exampleson", "test file")


class Registry:
    def __init__(self, record: NpiRecord) -> None:
        self.record = record

    def lookup(self, npi: str) -> NpiRecord:
        return self.record


def _with(world: World, **outside: object) -> World:
    world.engine._outside = replace(world.outside, **outside)  # pyright: ignore[reportPrivateUsage, reportArgumentType]
    return world


# ---- the Rx checklist, as code decides it ------------------------------------------


def test_a_missing_name_or_date_of_birth_is_missing_and_a_mismatch_is_invalid() -> None:
    seen = {
        "patient_first_name": Seen("Testa"),
        "patient_last_name": Seen("Sampleton"),
    }
    assert check_patient(seen, None).status == "missing"
    seen["patient_dob"] = Seen("1957-03-04", "DOB: 03/04/1957", 1)
    ok = check_patient(seen, ("Testa", "Sampleton", "1957-03-04"))
    assert (ok.status, ok.page, ok.quote) == ("ok", 1, "DOB: 03/04/1957")
    assert check_patient(seen, ("Testa", "Other", "1957-03-04")).status == "invalid"


def test_the_npi_check_digit_enrollment_and_registry() -> None:
    npi = Seen(NPI, f"NPI: {NPI}", 1)
    assert check_npi(None, "", Enrollment(False)).status == "missing"
    assert check_npi(Seen("1234567890"), "", Enrollment(False)).status == "invalid"
    # Not Medicare: enrollment is not needed.
    assert check_npi(npi, "Pat Exampleson", Enrollment(False)).status == "ok"
    # Medicare with no file set: "Not checked", never OK.
    unchecked = check_npi(npi, "Pat Exampleson", Enrollment(True))
    assert unchecked.status == "not_checked"
    assert "No Order and Referring file is set" in unchecked.why
    assert check_npi(npi, "", Enrollment(True, enrolled=False)).status == "invalid"
    assert check_npi(npi, "", Enrollment(True, enrolled=True)).status == "ok"
    other = Enrollment(False, registry_found=True, registry_name="Otherdoc")
    assert check_npi(npi, "Pat Exampleson", other).status == "invalid"
    same = Enrollment(False, registry_found=True, registry_name="Exampleson")
    assert check_npi(npi, "Dr. Pat Exampleson", same).status == "ok"
    assert check_npi(npi, "", Enrollment(False, registry_found=False)).status == "invalid"


def test_a_signature_date_below_high_is_not_legible_and_a_length_on_the_order_counts() -> None:
    assert check_signature_date(None).status == "missing"
    medium = check_signature_date(Seen("2026-11-02", "Signed: 11/02/2026", 1, "medium"))
    assert medium.status == "invalid" and medium.problem == "Rx: signature date illegible"
    assert check_signature_date(Seen("2026-11-02", "", 1, "confirmed")).status == "ok"
    assert check_length_of_need(None, None).status == "missing"
    assert check_length_of_need(None, 12).status == "ok"


def test_a_run_and_a_same_or_similar_result_read_back_as_kept() -> None:
    from datetime import UTC, datetime

    from connect.modules.intake.domain.order_checks import (
        ChecksRun,
        RuleUsed,
        SameSimilarResult,
    )

    at = datetime(2026, 11, 23, 9, 51, tzinfo=UTC)
    run = ChecksRun(
        at=at,
        order_type="new_setup",
        payer_id="DEMO2",
        payer_name="Medicare",
        codes=("E0601",),
        rules=(RuleUsed(UUID(int=5), "CPAP", 3, "client"),),
        rx=RxResult((RxItem("length_of_need", "missing", "No length of need."),)),
    )
    assert run_of(run_json(run)) == run
    assert run.matrix == "New setup x Medicare x E0601"
    assert run.versions == "Rules run: CPAP v3, Rx checks v2"
    result = SameSimilarResult(False, "None found.", "Noridian Medicare Portal", at, ("E0601",), 5)
    assert same_similar_of(same_similar_json(result)) == result
    kept = with_result(with_result(None, result), replace(result, checked_at=at.replace(hour=10)))
    assert [r.checked_at.hour for r in on_file(kept)] == [10, 9]


# ---- rule sets limited to order types (the matrix) ---------------------------------


def _set(rule_id: int, *, order_types: tuple[str, ...] = (), **more: object) -> RuleSet:
    return RuleSet(
        id=UUID(int=rule_id),
        source="client",
        hcpcs="E0601",
        payer_id="",
        version=1,
        requirements=(Requirement("document", "prescription", "Rx"),),
        order_types=order_types,
        **more,  # type: ignore[arg-type]
    )


def test_a_set_for_one_order_type_wins_for_that_type_and_is_left_out_for_others() -> None:
    every = _set(1)
    resupply = _set(2, order_types=("resupply",))
    assert rules_for("E0601", "", [every, resupply], "resupply") == (resupply,)
    assert rules_for("E0601", "", [every, resupply], "new_setup") == (every,)
    # No order type given: as before order types.
    assert rules_for("E0601", "", [resupply], "") == (resupply,)


def test_a_block_limited_to_an_order_type_is_left_out_for_another() -> None:
    root = Group(
        "all",
        (
            Requirement("document", "prescription", "Rx"),
            Group("all", (Requirement("document", "study", "Study"),), order_types=("new_setup",)),
        ),
    )
    new = for_code(root, "E0601", "new_setup")
    again = for_code(root, "E0601", "resupply")
    assert new is not None and len(new.children) == 2
    assert again is not None and len(again.children) == 1
    facts = Facts(frozenset({"prescription"}), frozenset(), frozenset(), "", "")
    rules = [RuleSet(UUID(int=3), "client", "E0601", "", 1, (), tree=root)]
    assert qualify([OrderItem("E0601")], "", facts, rules, order_type="resupply").qualifies
    assert not qualify([OrderItem("E0601")], "", facts, rules, order_type="new_setup").qualifies


def test_order_types_are_kept_in_the_body_and_an_unknown_one_is_refused() -> None:
    body = {
        "order_types": ["new_setup"],
        "requirements": [
            {"kind": "document", "key": "prescription", "label": "Rx", "order_types": ["resupply"]}
        ],
    }
    kept = validate_requirements(body)
    assert kept["order_types"] == ["new_setup"]
    assert kept["requirements"][0]["order_types"] == ["resupply"]
    plain = validate_requirements(
        {"requirements": [{"kind": "document", "key": "study", "label": "S"}]}
    )
    assert "order_types" not in plain and "order_types" not in plain["requirements"][0]
    with pytest.raises(ValidationError, match="unknown order type"):
        validate_requirements({**body, "order_types": ["rental_forever"]})


# ---- the checks on an order ----------------------------------------------------------


async def test_a_clean_sample_order_shows_the_matrix_and_every_rx_item() -> None:
    world = World()
    case = await world.one()
    run = case.checks_run
    assert run is not None and not run.rx.blocking
    assert run.matrix == "New setup x Sample Health Plan x E0601, E0562"
    assert [item.status for item in run.rx.items] == ["ok"] * 6
    signature = next(item for item in run.rx.items if item.key == "signature")
    assert signature.page == 1 and "Pat Exampleson" in signature.quote
    assert any(
        line.startswith("Rules run:") and "Rx checks v2" in line for line in world.said(case)
    )


async def test_a_missing_signature_blocks_and_a_missing_length_of_need_only_warns() -> None:
    world = World()
    case = await world.one(WITHOUT_RX)
    assert (case.stage, case.waiting_for) == ("documents", "doctor")
    # The signature blocks and goes to the doctor; the length of need is not asked by code.
    assert case.missing == ("Rx: practitioner signature missing",)
    body = world.outbox.all("fax")[0].body
    assert "Rx: Practitioner signature" in body and "Length of need" not in body
    view = CaseChecksModel.of(case)
    assert not view.complete
    assert view.problems == ["Rx: practitioner signature missing"]
    assert view.warnings == ["Warning: length of need not given"]
    assert view.run is not None and view.run.rx_summary == "Invalid - 1 issue"
    need = next(item for item in view.run.rx if item.key == "length_of_need")
    assert need.warning and need.status == "missing"
    assert (view.documents_present, len(view.documents)) == (2, 2)
    assert "Warning: length of need not given." in world.said(case)


async def test_a_missing_length_of_need_alone_leaves_a_clean_order_with_a_warning() -> None:
    world = World()
    case = await world.one(CPAP_FAX.replace("   Length of need: 99", ""))
    assert case.stage != "documents" and case.waiting_for != "doctor"
    assert case.missing == ()
    assert world.outbox.all("fax") == []
    run = case.checks_run
    assert run is not None and not run.rx.blocking
    assert [item.key for item in run.rx.warnings] == ["length_of_need"]
    assert run.rx.summary == "OK - 1 warning"
    view = CaseChecksModel.of(case)
    assert view.complete and view.problems == []
    assert view.warnings == ["Warning: length of need not given"]
    # Not added to the request to the doctor by code.
    from connect.modules.intake.application.request_forms import rx_lines, rx_missing

    assert rx_lines(case) == () and rx_missing(case) == ()


def test_a_length_of_need_that_is_not_months_warns_as_not_valid() -> None:
    bad = check_length_of_need(Seen("0", "Length of need: 0", 1), None)
    assert bad.status == "invalid" and bad.warning
    assert bad.problem == "Warning: length of need not valid"
    assert check_length_of_need(Seen("13", "LON 13", 1), None).status == "ok"
    # Every other Rx item still blocks.
    signature = RxItem("signature", "missing", "No signature.")
    result = RxResult((signature, bad))
    assert result.blocking == (signature,) and result.warnings == (bad,)
    assert result.summary == "Invalid - 1 issue"


async def test_medicare_enrollment_is_not_checked_without_the_file_and_never_shown_ok() -> None:
    world = World()
    case = await world.one(MEDICARE)
    assert case.checks_run is not None
    npi = next(item for item in case.checks_run.rx.items if item.key == "npi")
    assert npi.status == "not_checked"
    # "Not checked" does not stop a clean order; it is shown plainly.
    assert case.stage != "documents"
    assert "Rx: npi valid / enrolled not checked" in CaseChecksModel.of(case).problems


async def test_a_practitioner_not_enrolled_blocks_a_medicare_order() -> None:
    enrollment = Enrolled(False)
    world = _with(World(), enrollment=enrollment)
    case = await world.one(MEDICARE)
    assert enrollment.asked == [NPI]
    assert (case.stage, case.waiting_for) == ("documents", "doctor")
    assert case.missing == ("Rx: npi valid / enrolled not valid",)
    enrolled = _with(World(), enrollment=Enrolled(True))
    assert (await enrolled.one(MEDICARE)).stage != "documents"
    failing = _with(World(), enrollment=Enrolled(fail=True))
    case = await failing.one(MEDICARE)
    assert case.checks_run is not None
    item = next(i for i in case.checks_run.rx.items if i.key == "npi")
    assert item.status == "not_checked" and "could not be read" in item.why


async def test_the_registry_naming_another_practitioner_makes_the_npi_invalid() -> None:
    record = NpiRecord(NPI, True, True, True, "Other", "Doctorson")
    world = _with(World(), npi_registry=Registry(record))
    case = await world.one()
    assert case.missing == ("Rx: npi valid / enrolled not valid",)


async def test_a_rule_set_for_resupply_only_is_not_used_on_a_new_setup() -> None:
    world = World()
    rules = world.store.rules[RULES_CPAP]
    world.store.rules[RULES_CPAP] = replace(rules, order_types=("resupply",))
    case = await world.one()
    # E0601 now has no rules for a new setup: a person qualifies it.
    assert case.reason == "qualify_by_hand"
    assert "E0601" in case.detail


async def test_rerun_checks_is_said_in_the_activity_with_the_versions() -> None:
    world = World()
    case = await world.one(WITHOUT_RX)
    fixed = replace(
        case,
        values=(
            *case.values,
            *(
                replace(value, name=name, value=text, source="person", confidence="confirmed")
                for value, name, text in (
                    (case.values[0], "practitioner_signature", "Pat Exampleson"),
                    (case.values[0], "length_of_need", "99"),
                )
            ),
        ),
    )
    await world.store.save_case(fixed)
    again = await world.desk.recheck(TENANT, ACTOR, case.id)
    said = world.said(case)
    assert "A person re-ran the checks." in said
    assert any(line.startswith("Rules run:") for line in said)
    assert again.checks_run is not None
    assert not again.checks_run.rx.blocking
    assert again.stage != "documents"


async def test_rerun_needs_an_order() -> None:
    world = World()
    case = await world.one()
    bare = replace(case, order_id=None)
    await world.store.save_case(bare)
    with pytest.raises(ConflictError):
        await world.engine.recheck(TENANT, case.id, by=USER)


# ---- Same or Similar with its source, on the patient's file ------------------------


async def test_same_or_similar_is_kept_with_its_source_and_on_the_patients_file() -> None:
    world = World()
    case = await world.one()
    result = case.same_similar_check
    assert result is not None
    assert (result.source, result.years, result.codes) == ("Simulator", 5, ("E0601", "E0562"))
    assert result.result_label == "Clear" and result.case_number == case.number
    assert case.patient_id is not None
    kept = await world.patients.same_similar(TENANT, case.patient_id)
    assert [r.case_number for r in kept] == [case.number]
    assert any("saved to the patient's file" in line for line in world.said(case))
    # A save of the patient screen keeps it.
    patient = world.patient(case.patient_id)
    await world.patients.save(
        replace(patient, details=replace(patient.details, phone="5550100777"))
    )
    assert await world.patients.same_similar(TENANT, case.patient_id) == kept
    # A later order for the same patient sees it.
    later = await world.desk.same_similar_on_file(TENANT, case.id)
    assert later == kept
    view = CaseChecksModel.of(case)
    assert view.same_similar is not None and view.same_similar.source == "Simulator"
