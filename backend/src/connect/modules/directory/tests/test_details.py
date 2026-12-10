"""The plainer details of doctors, places and facility groups (t_0086): how they are
cleaned, read back from storage, kept when a caller leaves them out, and that a second rep
is one of the organization's people. All names and numbers are invented."""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import pytest

from connect.modules.directory.domain.details import (
    GroupDetails,
    PersonDetails,
    PlaceDetails,
    clean_group_details,
    person_details_of,
    place_details_of,
    stored,
)
from connect.modules.directory.tests.test_records import REP, STRANGER, TENANT, USER, Rig
from connect.platform.common.errors import ValidationError


async def test_a_doctors_details_are_cleaned_and_kept_when_left_out() -> None:
    rig = Rig()
    riley = await rig.person(
        details=PersonDetails(
            prefix="DR",
            middle_name="  Quinn  ",
            mobile="1 (555) 010-0400",
            secondary_rep_user_id=REP,
            is_marketing_rep=True,
            medicaid_primary=True,
            medicaid_taxonomy=" 332b00000x ",
            additional_notes=" Prefers mornings ",
        )
    )
    assert (riley.details.middle_name, riley.details.mobile) == ("Quinn", "5550100400")
    assert riley.details.medicaid_taxonomy == "332B00000X"
    assert riley.details.additional_notes == "Prefers mornings"
    # A caller that does not send details (the newer screens) keeps them.
    changed = await rig.directory.change_person(
        TENANT, USER, riley.id, replace(riley, city="X", details=PersonDetails()), keep_details=True
    )
    assert (changed.city, changed.details.prefix) == ("X", "DR")
    with pytest.raises(ValidationError, match="the prefix"):
        await rig.person(details=PersonDetails(prefix="KING"))
    with pytest.raises(ValidationError, match="taxonomy"):
        await rig.person(details=PersonDetails(medicaid_taxonomy="12345"))
    with pytest.raises(ValidationError, match="your organization's people"):
        await rig.person(details=PersonDetails(secondary_rep_user_id=STRANGER))


async def test_a_places_details_hold_the_crm_tab() -> None:
    rig = Rig()
    center = await rig.place(
        details=PlaceDetails(
            location_id=" L-7 ",
            sales_stage="QUALIFIED",
            crm_probability=60,
            crm_description="Two pulmonologists",
        )
    )
    assert (center.details.location_id, center.details.sales_stage) == ("L-7", "QUALIFIED")
    assert center.details.crm_probability == 60
    with pytest.raises(ValidationError, match="0 to 100"):
        await rig.place("Other", details=PlaceDetails(crm_probability=120))
    with pytest.raises(ValidationError, match="sales stage"):
        await rig.place("Other", details=PlaceDetails(sales_stage="MAYBE"))
    kept = await rig.directory.change_place(
        TENANT, USER, center.id, replace(center, details=PlaceDetails()), keep_details=True
    )
    assert kept.details.location_id == "L-7"
    cleared = await rig.directory.change_place(
        TENANT, USER, center.id, replace(center, details=PlaceDetails())
    )
    assert cleared.details == PlaceDetails()


async def test_a_groups_code_and_contacts() -> None:
    rig = Rig()
    north = await rig.groups.add_group(
        TENANT, USER, "North", details=GroupDetails(code=" n1 ", phone="555-010-0500")
    )
    assert (north.details.code, north.details.phone) == ("N1", "5550100500")
    renamed = await rig.groups.change_group(TENANT, USER, north.id, "North system")
    assert renamed.details.code == "N1"
    with pytest.raises(ValidationError, match="valid email"):
        clean_group_details(GroupDetails(email="nope"))


def test_details_survive_storage_and_ignore_unknown_keys() -> None:
    details = PersonDetails(prefix="DR", secondary_rep_user_id=REP)
    assert person_details_of(stored(details)) == details
    assert person_details_of({"prefix": "DR", "shoe_size": 9}).prefix == "DR"
    assert person_details_of(None) == PersonDetails()
    assert place_details_of({"crm_probability": "high"}).crm_probability is None
    assert person_details_of({"secondary_rep_user_id": "not-an-id"}).secondary_rep_user_id is None
    assert isinstance(stored(details)["secondary_rep_user_id"], str)
    assert UUID(stored(details)["secondary_rep_user_id"]) == REP
