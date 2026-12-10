"""The fuller patient and order records, and the rules carried over from the existing
Connect Answer's screens."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.domain.records import bmi
from connect.modules.intake.tests.fakes import TENANT, USER, World
from connect.platform.common.errors import ConflictError, ValidationError

ADMIN = Actor(USER, administrator=True)

PATIENT: dict[str, Any] = {
    "first_name": "Testa",
    "last_name": "Sampleton",
    "dob": "03/04/1957",
    "gender": "F",
    "contact_methods": ["TEXT"],
    "mobile": "(555) 010-0142",
    "address": "12 Example Street",
    "city": "Faketown",
    "state": "tx",
    "zip": "75001",
    "insurances": [
        {
            "kind": "P",
            "policy_number": "ZZT0001234",
            "payer_id": "SHP01",
            "payer_name": "Sample Health Plan",
            "relationship": "S",
            "starts": "01/01/2026",
            "group_number": "GRP0099",
            "covered_percent": 80,
        }
    ],
}


async def _save(world: World, case_id: Any, **changes: Any) -> None:
    await world.desk.save_patient(TENANT, ADMIN, case_id, {**PATIENT, **changes})


async def _refused(world: World, case_id: Any, message: str, **changes: Any) -> None:
    with pytest.raises(ValidationError, match=message):
        await _save(world, case_id, **changes)


async def test_a_saved_patient_carries_the_full_record_and_the_order_follows() -> None:
    world = World()
    case = await world.one()
    await _save(
        world,
        case.id,
        first_name="Tessa",
        language="es",
        weight_lbs=180,
        height_ft=5,
        height_in=6,
        contacts=[
            {
                "kind": "PEMC",
                "relationship": "SO",
                "first_name": "Sam",
                "last_name": "Sampleton",
                "phone": "555-010-0143",
            }
        ],
        addresses=[
            {
                "kind": "D",
                "line1": "9 Depot Road",
                "city": "Faketown",
                "state": "TX",
                "zip": "75002",
            }
        ],
    )
    _case, patient, _order = await world.desk.record(TENANT, case.id)
    assert patient is not None
    details = patient.details
    assert (details.first_name, details.dob, details.state, details.mobile) == (
        "Tessa",
        "1957-03-04",
        "TX",
        "5550100142",
    )
    assert details.contacts[0].relationship == "SO" and details.addresses[0].kind == "D"
    policy = details.insurances[0]
    assert (policy.starts, policy.covered_percent, policy.patient_percent) == ("2026-01-01", 80, 20)
    assert (details.member_id, details.payer_name) == ("ZZT0001234", "Sample Health Plan")
    assert bmi(details.weight_lbs, details.height_ft, details.height_in) == 29.0
    saved = world.case(case)
    assert saved.value("patient_first_name") == "tessa"
    name = next(value for value in saved.values if value.name == "patient_first_name")
    assert (name.raw, name.source) == ("Tessa", "person")


async def test_the_patient_rules_of_the_existing_screens_are_kept() -> None:
    world = World()
    case = await world.one()
    await _refused(world, case.id, "first and a last name", last_name="")
    await _refused(world, case.id, "needs a date of birth", dob="")
    await _refused(world, case.id, "cannot be in the future", dob="01/01/2099")
    await _refused(world, case.id, "before 1911", dob="01/01/1900")
    await _refused(world, case.id, "date of death", death_date="01/01/1950")
    await _refused(world, case.id, "choose the gender", gender="")
    await _refused(world, case.id, "from the list", gender="Q")
    await _refused(world, case.id, "reach the patient by text", mobile="")
    await _refused(world, case.id, "reach the patient by email", contact_methods=["EMAIL"])
    await _refused(world, case.id, "10-digit", mobile="12345")
    await _refused(world, case.id, "line 1, city, state", city="")
    await _refused(
        world,
        case.id,
        "mobile, a phone or an email",
        contacts=[{"kind": "PEMC", "relationship": "SO", "first_name": "A", "last_name": "B"}],
    )


async def test_the_insurance_rules_of_the_existing_screens_are_kept() -> None:
    world = World()
    case = await world.one()
    primary = PATIENT["insurances"][0]
    secondary = {**primary, "kind": "S", "policy_number": "SEC1"}
    await _refused(world, case.id, "needs a primary", insurances=[secondary])
    await _refused(world, case.id, "primary or secondary", insurances=[{**primary, "kind": "T"}])
    await _refused(world, case.id, "one active insurance of each", insurances=[primary, primary])
    await _refused(world, case.id, "policy number", insurances=[{**primary, "policy_number": ""}])
    await _refused(world, case.id, "insured person", insurances=[{**primary, "relationship": "P"}])
    await _refused(
        world, case.id, "before its start", insurances=[{**primary, "ends": "12/31/2025"}]
    )
    await _refused(
        world, case.id, "between 0 and 100", insurances=[{**primary, "covered_percent": 120}]
    )
    # An ended primary does not count: the secondary then has nothing to follow.
    ended = {**primary, "starts": "01/01/2025", "ends": "06/30/2025"}
    await _refused(world, case.id, "needs a primary", insurances=[ended, secondary])
    # Self pay stands alone and needs no policy number.
    await _save(world, case.id, insurances=[{"kind": "SP"}])
    await _save(world, case.id, insurances=[primary, secondary])


async def test_insurances_are_policies_in_coverage_and_self_pay_stays_with_the_patient() -> None:
    world = World()
    case = await world.one()
    primary = PATIENT["insurances"][0]
    await _save(world, case.id, insurances=[primary, {"kind": "SP", "notes": "Pays at setup"}])
    patient_id = world.case(case).patient_id
    assert patient_id is not None
    [policy] = world.policy_store.rows.values()
    assert (policy.contact_id, policy.level, policy.member_id, policy.payer_id) == (
        patient_id,
        "P",
        "ZZT0001234",
        "SHP01",
    )
    assert (policy.group_number, policy.benefits.covered_percent) == ("GRP0099", 80)
    held = world.profile_store.rows[patient_id].held
    assert [row["kind"] for row in held["insurances"]] == ["SP"]  # pyright: ignore[reportIndexIssue, reportGeneralTypeIssues, reportUnknownVariableType]
    # Read back the same way: the policy, then the self pay row.
    _case, patient, _order = await world.desk.record(TENANT, case.id)
    assert patient is not None
    assert [i.kind for i in patient.details.insurances] == ["P", "SP"]
    # Saved again unchanged: the same policy, nothing added. Taken off: kept, inactive.
    await _save(world, case.id, insurances=[primary])
    assert [p.id for p in world.policy_store.rows.values()] == [policy.id]
    await _save(world, case.id, insurances=[{"kind": "SP"}])
    assert [p.active for p in world.policy_store.rows.values()] == [False]
    # Found again by the member id the policy carries.
    found = await world.patients.find(TENANT, replace(patient.details, member_id="ZZT 0001234"))
    assert [p.id for p in found] == [patient_id]


async def test_a_saved_order_keeps_its_fields_and_is_priced_again() -> None:
    world = World()
    case = await world.one()
    order = await world.desk.save_order(
        TENANT,
        ADMIN,
        case.id,
        {
            "order_type": "CP",
            "priority": "HIGH",
            "place_of_service": "12",
            "length_of_need": 99,
            "delivery_type": "D",
            "physician_name": "Pat Exampleson",
            "physician_npi": "1999999984",
            "physician_fax": "(555) 010-0199",
            "order_date": "11/02/2026",
            "signed_date": "11/02/2026",
            "scheduling_instructions": "Call before arriving.",
            "pending_information": ["SGRX"],
            "delivery_address": {
                "kind": "D",
                "line1": "9 Depot Road",
                "city": "Faketown",
                "state": "TX",
                "zip": "75002",
            },
            "items": [
                {"hcpcs": "e0601", "units": 1, "diagnoses": ["G47.33"], "price_type": "RENT"},
                {"hcpcs": "A7030", "units": 2, "diagnoses": ["G47.33"], "modifiers": ["NU"]},
            ],
        },
    )
    assert order.extras.order_type == "CP" and order.extras.length_of_need == 99
    assert order.extras.delivery_address.line1 == "9 Depot Road"
    first, second = order.items
    assert (first.hcpcs, first.price_type, first.charge_cents, first.authorization_required) == (
        "E0601",
        "RENT",
        90000,
        True,
    )
    assert (second.hcpcs, second.units, second.modifiers, second.charge_cents) == (
        "A7030",
        2,
        ("NU",),
        None,
    )
    saved = world.case(case)
    assert saved.all("hcpcs_codes") == ("E0601", "A7030")
    assert saved.value("physician_fax") == "5550100199"


async def test_the_order_rules_are_kept() -> None:
    world = World()
    case = await world.one()

    async def refused(message: str, **changes: Any) -> None:
        with pytest.raises(ValidationError, match=message):
            await world.desk.save_order(
                TENANT, ADMIN, case.id, {"items": [{"hcpcs": "E0601"}], **changes}
            )

    await refused("on the order twice", items=[{"hcpcs": "E0601"}, {"hcpcs": "e0601"}])
    await refused("needs an HCPCS", items=[{"units": 1}])
    await refused("at least 1", items=[{"hcpcs": "E0601", "units": 0}])
    await refused("given twice", items=[{"hcpcs": "E0601", "diagnoses": ["G47.33", "g4733"]}])
    await refused("four modifiers", items=[{"hcpcs": "E0601", "modifiers": ["RR"] * 5}])
    await refused("from the list", items=[{"hcpcs": "E0601", "price_type": "LEASE"}])
    await refused("1 to 98 months", length_of_need=120)
    await refused("NPI has 10 digits", physician_npi="12345")
    await refused("from the list", order_type="NOPE")
    await refused("line 1, city, state", delivery_address={"line1": "9 Depot Road"})

    closed = await world.one("FAX COVER SHEET\nNothing else\n")
    with pytest.raises(ConflictError):
        await world.desk.save_order(TENANT, ADMIN, closed.id, {})
    with pytest.raises(ConflictError):
        await world.desk.save_patient(TENANT, ADMIN, closed.id, PATIENT)
