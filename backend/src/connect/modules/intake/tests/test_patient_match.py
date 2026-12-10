"""Patient match review: the score, the fields side by side, and copying contact details
from the fax only when a person ticks the box."""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID

from connect.modules.intake.domain.case import Resolution
from connect.modules.intake.domain.matching import WEIGHTS, contact_changes, rank, score_match
from connect.modules.intake.domain.orders import Patient, PatientDetails
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, World

FAX = PatientDetails(
    first_name="Testa",
    last_name="Sampleton",
    dob="1957-03-04",
    phone="5550100142",
    address="12 Example Street",
    city="Faketown",
    state="TX",
    zip="75001",
    member_id="ZZT0001234",
)


def _patient(number: int, **changes: str) -> Patient:
    return Patient(UUID(int=number), TENANT, replace(FAX, **changes), NOW)  # pyright: ignore[reportArgumentType]


def test_the_weights_add_up_to_100_and_birth_date_and_member_id_weigh_most() -> None:
    assert sum(WEIGHTS.values()) == 100
    assert max(WEIGHTS, key=lambda field: WEIGHTS[field]) in ("dob", "member_id")
    assert WEIGHTS["dob"] == WEIGHTS["member_id"] > WEIGHTS["name"] > WEIGHTS["phone"]


def test_every_field_the_same_scores_100() -> None:
    match = score_match(FAX, _patient(1))
    assert match.score == 100
    assert [(line.field, line.result) for line in match.fields] == [
        ("name", "same"),
        ("dob", "same"),
        ("phone", "same"),
        ("address", "same"),
        ("member_id", "same"),
    ]


def test_a_field_that_differs_or_is_missing_scores_nothing_and_says_so() -> None:
    match = score_match(
        FAX,
        _patient(
            1, first_name="Testa M.", phone="5550109931", address="88 Birch Road", member_id=""
        ),
    )
    results = {line.field: line.result for line in match.fields}
    assert results == {
        "name": "same",  # a middle initial added is the same name
        "dob": "same",
        "phone": "differs",
        "address": "differs",
        "member_id": "missing",
    }
    assert match.score == WEIGHTS["name"] + WEIGHTS["dob"]
    phone = next(line for line in match.fields if line.field == "phone")
    assert (phone.fax, phone.on_file) == ("5550100142", "5550109931")
    assert match.differs("phone") and match.differs("address")


def test_names_in_either_order_match_and_another_last_name_does_not() -> None:
    swapped = replace(FAX, first_name="Sampleton", last_name="Testa")
    assert score_match(swapped, _patient(1)).fields[0].result == "same"
    other = score_match(FAX, _patient(1, last_name="Exampleton"))
    assert other.fields[0].result == "differs"


def test_candidates_are_ranked_best_first() -> None:
    near = _patient(1, phone="5550109931")
    far = _patient(2, dob="1957-11-20", member_id="OTHER777")
    ranked = rank(FAX, [far, near])
    assert [match.patient_id for match in ranked] == [near.id, far.id]
    assert ranked[0].score > ranked[1].score


def test_contact_changes_copy_only_what_the_fax_gives_and_differs() -> None:
    on_file = replace(FAX, phone="5550109931", address="88 Birch Road", zip="75002")
    assert contact_changes(FAX, on_file) == {
        "phone": "5550100142",
        "address": "12 Example Street",
        "address2": "",
        "city": "Faketown",
        "state": "TX",
        "zip": "75001",
        "county": "",
    }
    assert contact_changes(FAX, FAX) == {}
    assert contact_changes(replace(FAX, phone="", address=""), on_file) == {}


def test_a_phone_on_file_as_the_mobile_is_not_copied_over_the_home_phone() -> None:
    on_file = replace(FAX, phone="5550109931", mobile="(555) 010-0142")
    assert contact_changes(FAX, on_file) == {}


def test_a_new_address_replaces_the_old_one_as_a_whole() -> None:
    on_file = replace(
        FAX, address="88 Birch Road", address2="Unit 4", city="Oldtown", zip="75002", county="Old"
    )
    # The fax gives the street and the zip only: nothing of the old address is kept.
    fax = replace(FAX, city="", state="")
    assert contact_changes(fax, on_file) == {
        "address": "12 Example Street",
        "address2": "",
        "city": "",
        "state": "",
        "zip": "75001",
        "county": "",
    }


LOOKALIKE = (
    CPAP_FAX.replace("ZZT0001234", "OTHER777")
    .replace("(555) 010-0142", "(555) 010-0177")
    .replace("12 Example Street", "40 Sample Lane")
    .replace("75001", "75999")
    .replace("E0601, E0562", "E0570")
)


async def _which_patient(world: World) -> tuple[UUID, UUID]:
    first = await world.one()
    second = await world.one(LOOKALIKE)
    assert second.reason == "which_patient"
    return first.patient_id or UUID(int=0), second.id


async def test_the_comparison_lists_each_candidate_with_the_fields_side_by_side() -> None:
    world = World()
    patient_id, case_id = await _which_patient(world)
    item = world.open_item(world.store.cases[case_id])
    fax, ranked = await world.desk.match(TENANT, item.id)
    assert (fax.first_name, fax.member_id) == ("Testa", "OTHER777")
    assert [match.patient_id for match in ranked] == [patient_id]
    results = {line.field: line.result for line in ranked[0].fields}
    assert results == {
        "name": "same",
        "dob": "same",
        "phone": "differs",
        "address": "differs",
        "member_id": "differs",
    }
    assert ranked[0].score == 50


async def test_ticking_the_box_updates_phone_and_address_and_says_which_fields() -> None:
    world = World()
    patient_id, case_id = await _which_patient(world)
    item = world.open_item(world.store.cases[case_id])
    await world.engine.resolve(
        TENANT, item.id, Resolution(str(patient_id), {"update_contact": "yes"}), by=USER
    )
    details = world.patient(patient_id).details
    assert (details.phone, details.address, details.zip) == (
        "5550100177",
        "40 Sample Lane",
        "75999",
    )
    # The member ID is not contact detail: it is left as it was on file.
    assert details.member_id == "ZZT0001234"
    said = world.said(world.store.cases[case_id])
    assert "A person updated the patient's phone and address on file from the fax." in said
    joined = " ".join(said)
    for secret in ("5550100177", "40 Sample Lane", "75999"):
        assert secret not in joined


async def test_without_the_tick_the_patient_on_file_is_never_changed() -> None:
    world = World()
    patient_id, case_id = await _which_patient(world)
    before = world.patient(patient_id).details
    item = world.open_item(world.store.cases[case_id])
    await world.engine.resolve(TENANT, item.id, Resolution(str(patient_id)), by=USER)
    assert world.patient(patient_id).details == before
    assert world.store.cases[case_id].patient_id == patient_id
    assert not any("updated the patient" in line for line in world.said())
