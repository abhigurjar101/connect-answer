"""The doctor and facility directories as Intake uses them: what the engine does with an
entry found from a fax, and what a client's people do through Intake's routes. The rules
themselves (the NPI check, finding an entry, a second entry) are tested with the
`directory` module, which keeps the records."""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import pytest

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.directory import Doctor, Facility
from connect.modules.intake.domain.rules import Payer, match_payers
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, World
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)

ADMIN = Actor(USER, administrator=True)
MEMBER = Actor(UUID("44444444-4444-4444-8444-444444444444"), administrator=False)
NPI = "1999999984"  # the NPI on the sample fax; its check digit is right
NO_FAX_LINE = CPAP_FAX.replace("   Fax: (555) 010-0199", "")


def _doctor(**changes: object) -> Doctor:
    doctor = Doctor(
        id=UUID(int=7),
        tenant_id=TENANT,
        first_name="Pat",
        last_name="Exampleson",
        created_at=NOW,
        updated_at=NOW,
        npi=NPI,
        fax="5550100199",
    )
    return replace(doctor, **changes)  # pyright: ignore[reportArgumentType]


def _facility(**changes: object) -> Facility:
    facility = Facility(
        id=UUID(int=8), tenant_id=TENANT, name="Sample Sleep Center", created_at=NOW, updated_at=NOW
    )
    return replace(facility, **changes)  # pyright: ignore[reportArgumentType]


async def _settle(world: World, case: Case, action: str, **values: str) -> Case:
    item = world.open_item(case)
    return await world.engine.resolve(TENANT, item.id, Resolution(action, values), by=USER)


def _value(case: Case, name: str):  # type: ignore[no-untyped-def]
    return next(value for value in case.values if value.name == name)


# ---- the domain -------------------------------------------------------------------------


def test_an_inactive_payer_is_not_matched_and_the_others_match_as_before() -> None:
    payers = [Payer("SHP01", "Sample Health Plan", ("Sample Health",)), Payer("OLD", "Old Plan")]
    assert [g.payer.payer_id for g in match_payers("Sample Health", payers)] == ["SHP01"]
    assert [g.payer.payer_id for g in match_payers("Old Plan", payers)] == ["OLD"]
    payers[1] = replace(payers[1], active=False)
    assert match_payers("Old Plan", payers) == ()


# ---- the engine -------------------------------------------------------------------------


async def test_a_doctor_found_by_npi_fills_the_missing_fax_at_high() -> None:
    world = World()
    world.directory_store.people_rows[UUID(int=7)] = _doctor()
    case = await world.one(NO_FAX_LINE)
    assert case.stage == "authorization"
    fax = _value(case, "physician_fax")
    assert (fax.value, fax.confidence) == ("5550100199", "high")
    assert fax.why == "From your doctor directory, matched by NPI."
    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    assert (order.extras.physician_fax, order.extras.doctor_id) == ("5550100199", str(UUID(int=7)))
    assert len(world.directory_store.people_rows) == 1


async def test_a_doctor_found_by_name_and_fax_fills_the_phone_at_medium() -> None:
    world = World()
    world.directory_store.people_rows[UUID(int=7)] = _doctor(npi="", phone="5550100111")
    case = await world.one()
    phone = _value(world.case(case), "physician_phone")
    assert (phone.value, phone.confidence) == ("5550100111", "medium")
    assert len(world.directory_store.people_rows) == 1  # found, so not added again


async def test_a_different_fax_number_asks_a_person_and_changes_nothing() -> None:
    world = World()
    world.directory_store.people_rows[UUID(int=7)] = _doctor(fax="5550100188")
    case = await world.one()
    assert (case.stage, case.reason) == ("read", "doctor_differs")
    assert "(555) 010-0199" in case.detail and "(555) 010-0188" in case.detail
    assert _value(case, "physician_fax").value == "5550100199"
    assert world.directory_store.people_rows[UUID(int=7)].fax == "5550100188"
    assert [c.key for c in world.open_item(case).choices] == [
        "fax_update_directory",
        "fax_only",
        "directory",
        "close",
    ]

    case = await _settle(world, case, "fax_update_directory")
    assert case.stage == "authorization"
    updated = world.directory_store.people_rows[UUID(int=7)]
    assert (updated.fax, updated.updated_by) == ("5550100199", USER)


async def test_a_person_can_say_the_directory_is_right() -> None:
    world = World()
    world.directory_store.people_rows[UUID(int=7)] = _doctor(fax="5550100188")
    case = await world.one()
    case = await _settle(world, case, "directory")
    fax = _value(case, "physician_fax")
    assert (fax.value, fax.confidence, fax.changed) == ("5550100188", "confirmed", True)
    assert world.directory_store.people_rows[UUID(int=7)].fax == "5550100188"
    assert case.stage == "authorization"


async def test_an_unknown_doctor_with_a_valid_npi_is_added_from_the_fax() -> None:
    world = World()
    case = await world.one()
    [doctor] = world.directory_store.people_rows.values()
    assert (doctor.first_name, doctor.last_name, doctor.npi, doctor.fax) == (
        "Pat",
        "Exampleson",
        NPI,
        "5550100199",
    )
    assert doctor.source == "intake" and doctor.created_by is None
    assert "A new doctor was added to the directory." in world.said(case)
    # The next fax from that doctor finds the entry and adds nothing.
    other = CPAP_FAX.split("\f")[0].replace("E0601, E0562", "E0570")
    await world.one(other)
    assert len(world.directory_store.people_rows) == 1


async def test_shadow_does_not_write_the_directory() -> None:
    world = World(level="shadow")
    case = await world.one()
    assert world.directory_store.people_rows == {}
    assert "Shadow: would now add a new doctor to the directory." in world.said(case)


async def test_an_npi_with_a_wrong_check_digit_is_low_and_goes_to_a_person() -> None:
    world = World()
    case = await world.one(CPAP_FAX.replace(NPI, "1999999985"))
    assert (case.stage, case.reason) == ("read", "confirm_field")
    [choice] = world.open_item(case).choices
    assert (choice.key, choice.confidence) == ("physician_npi", "low")
    assert _value(case, "physician_npi").confidence == "low"
    assert world.directory_store.people_rows == {}
    case = await _settle(world, case, "values", physician_npi=NPI)
    assert case.stage == "authorization"
    assert [d.npi for d in world.directory_store.people_rows.values()] == [NPI]


async def test_the_chaser_uses_the_directory_fax_when_the_order_has_none() -> None:
    world = World()
    case = await world.one(NO_FAX_LINE.split("\f")[0])
    assert (case.stage, case.reason) == ("documents", "doctor_not_responding")
    assert "directory has none either" in case.detail
    [doctor] = (
        world.directory_store.people_rows.values()
    )  # added from the fax, without a fax number
    await world.desk.save_doctor(TENANT, ADMIN, doctor.id, replace(doctor, fax="555-010-0177"))
    case = await _settle(world, case, "retry")
    assert (case.stage, case.waiting_for) == ("documents", "doctor")
    assert world.outbox.all("fax")[0].to == "5550100177"
    assert "The doctor's fax number came from the doctor directory." in world.said(case)


async def test_a_facility_on_the_fax_is_added_then_found_again() -> None:
    world = World()
    with_facility = CPAP_FAX.replace(
        "Signed: 11/02/2026", "Signed: 11/02/2026\nFacility: Sample Sleep Center"
    ).replace("Signed: 11/02/2026", "Signed: 11/02/2026\nFacility NPI: 1234567893", 1)
    case = await world.one(with_facility)
    [facility] = world.directory_store.place_rows.values()
    assert (facility.name, facility.npi, facility.source) == (
        "Sample Sleep Center",
        "1234567893",
        "intake",
    )
    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    assert (order.extras.facility_id, order.extras.facility_name) == (
        str(facility.id),
        "Sample Sleep Center",
    )
    assert "A new facility was added to the directory." in world.said(case)
    await world.one(with_facility.split("\f")[0].replace("E0601, E0562", "E0570"))
    assert len(world.directory_store.place_rows) == 1


# ---- the desk ---------------------------------------------------------------------------


async def test_people_add_search_change_and_deactivate_doctors() -> None:
    desk = World().desk
    new = _doctor(npi="", fax="", first_name=" Riley ", last_name="Fixture", city="Faketown")
    with pytest.raises(PermissionDeniedError):
        await desk.add_doctor(TENANT, MEMBER, new)
    riley = await desk.add_doctor(
        TENANT, ADMIN, replace(new, npi="123 456 7893", phone="(555) 010-0300", state="tx")
    )
    assert (riley.first_name, riley.npi, riley.phone, riley.state) == (
        "Riley",
        "1234567893",
        "5550100300",
        "TX",
    )
    assert (riley.source, riley.created_by, riley.active) == ("person", USER, True)
    pat = await desk.add_doctor(TENANT, ADMIN, _doctor(npi=NPI))

    assert [d.last_name for d in (await desk.doctors(TENANT))[0]] == ["Exampleson", "Fixture"]
    for query, found in (
        ("riley", ["Fixture"]),
        ("fake", ["Fixture"]),
        ("1999", ["Exampleson"]),
        ("010-0300", ["Fixture"]),
        ("nobody", []),
    ):
        doctors, total = await desk.doctors(TENANT, query=query)
        assert ([d.last_name for d in doctors], total) == (found, len(found)), query
    page, total = await desk.doctors(TENANT, limit=1, offset=1)
    assert ([d.last_name for d in page], total) == (["Fixture"], 2)

    with pytest.raises(ValidationError, match="check digit"):
        await desk.add_doctor(TENANT, ADMIN, replace(new, npi="1234567890"))
    with pytest.raises(ConflictError, match=r"Riley Fixture \(NPI 1234567893\) is already"):
        await desk.add_doctor(TENANT, ADMIN, replace(new, last_name="Other", npi="1234567893"))
    with pytest.raises(ConflictError):
        await desk.save_doctor(TENANT, ADMIN, pat.id, replace(pat, npi="1234567893"))

    changed = await desk.save_doctor(TENANT, ADMIN, riley.id, replace(riley, specialty="Sleep"))
    assert (changed.specialty, changed.created_by, changed.source) == ("Sleep", USER, "person")

    gone = await desk.set_doctor_active(TENANT, ADMIN, riley.id, False)
    assert not gone.active
    assert [d.last_name for d in (await desk.doctors(TENANT))[0]] == ["Exampleson"]
    doctors, _total = await desk.doctors(TENANT, include_inactive=True)
    assert [d.last_name for d in doctors] == ["Exampleson", "Fixture"]
    assert (await desk.set_doctor_active(TENANT, ADMIN, riley.id, True)).active
    with pytest.raises(NotFoundError):
        await desk.set_doctor_active(TENANT, ADMIN, UUID(int=99), False)


async def test_people_keep_facilities_the_same_way() -> None:
    desk = World().desk
    center = await desk.add_facility(TENANT, ADMIN, _facility(kind="SLEEP", fax="5550100400"))
    assert center.kind == "SLEEP"
    with pytest.raises(ValidationError):
        await desk.add_facility(TENANT, ADMIN, _facility(kind="NOT_A_TYPE"))
    with pytest.raises(ConflictError, match="same fax number"):
        await desk.add_facility(
            TENANT, ADMIN, _facility(name="SAMPLE sleep center", fax="5550100400")
        )
    await desk.set_facility_active(TENANT, ADMIN, center.id, False)
    assert (await desk.facilities(TENANT))[1] == 0
    assert (await desk.facilities(TENANT, query="sleep", include_inactive=True))[1] == 1


async def test_a_doctor_chosen_on_an_order_must_be_in_the_directory() -> None:
    world = World()
    case = await world.one()
    [doctor] = world.directory_store.people_rows.values()
    with pytest.raises(ValidationError, match="not in the directory"):
        await world.desk.save_order(TENANT, ADMIN, case.id, {"doctor_id": str(UUID(int=99))})
    order = await world.desk.save_order(
        TENANT,
        MEMBER,
        case.id,
        {"doctor_id": str(doctor.id), "physician_npi": NPI, "physician_fax": "5550100199"},
    )
    assert order.extras.doctor_id == str(doctor.id)


async def test_payers_keep_their_directory_details() -> None:
    world = World()
    saved = await world.desk.save_payers(
        TENANT,
        ADMIN,
        [
            Payer(
                "SHP01",
                "Sample Health Plan",
                ("Sample Health",),
                "availity",
                phone="(555) 010-0500",
                fax="555.010.0501",
                claims_address="PO Box 1, Faketown, TX 75001",
                website="https://payer.example.test/providers",
                notes="Claims within 90 days.",
            ),
            Payer("OLD", "Old Plan", active=False),
        ],
    )
    assert (saved[0].phone, saved[0].fax, saved[0].active, saved[1].active) == (
        "5550100500",
        "5550100501",
        True,
        False,
    )
    with pytest.raises(ValidationError, match="website"):
        await world.desk.save_payers(TENANT, ADMIN, [Payer("X", "X", website="payer.example")])
    with pytest.raises(ValidationError, match="10-digit"):
        await world.desk.save_payers(TENANT, ADMIN, [Payer("X", "X", phone="12")])
