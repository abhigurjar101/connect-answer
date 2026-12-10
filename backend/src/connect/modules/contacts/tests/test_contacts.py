"""Contacts with storage in memory: the cleaning rules, the duplicate check on add, search,
changing, deactivating, links, merging with history, and the patient profile kept apart.
All names and numbers are invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from connect.modules.contacts.application.contacts import ContactService
from connect.modules.contacts.application.profiles import PatientProfileService
from connect.modules.contacts.domain.lists import DEFAULT_LISTS
from connect.modules.contacts.domain.people import (
    Address,
    PatientExtras,
    PatientProfile,
    Person,
    check_birth,
    clean_person,
    parse_date,
    search_terms,
)
from connect.modules.contacts.tests.fakes import FixedLists, MemoryContactStore, MemoryProfileStore
from connect.modules.reference.domain.lists import ListDef, options_from
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 11, 26, tzinfo=UTC)
PATIENT_LISTS = (
    ListDef("intake", "gender", "Gender", "Patient", options_from("M=Male; F=Female; O=Other")),
    ListDef("intake", "us_state", "State", "Patient", options_from("TX=Texas; VA=Virginia")),
    ListDef("intake", "address_type", "Address type", "Patient", options_from("P=Primary")),
    ListDef("intake", "contact_method", "Method", "Patient", options_from("TEXT=Text")),
    ListDef("intake", "race", "Race", "Patient", options_from("X=Example")),
)
RELATIONSHIPS = ListDef(
    "intake", "contact_relationship", "Relationship", "Patient", options_from("SO=Spouse")
)
ZONES = ListDef("intake", "time_zone", "Time zone", "Patient", options_from("CT=Central"))


class Followers:
    def __init__(self) -> None:
        self.told: list[tuple[UUID, UUID]] = []

    async def contact_merged(self, tenant_id: UUID, kept_id: UUID, merged_id: UUID) -> None:
        self.told.append((kept_id, merged_id))


class Rig:
    def __init__(self) -> None:
        self.store = MemoryContactStore()
        self.profile_store = MemoryProfileStore()
        self.followers = Followers()
        lists = FixedLists((*DEFAULT_LISTS, *PATIENT_LISTS))
        self.contacts = ContactService(
            self.store,
            lists,
            profiles=self.profile_store,
            followers=(self.followers,),
            now=lambda: NOW,
        )
        self.profiles = PatientProfileService(
            self.profile_store, self.store, lists, now=lambda: NOW
        )


def _person(**changes: object) -> Person:
    person = Person(UUID(int=0), TENANT, "Testa", "Sampleton", NOW, NOW, dob="1950-01-02")
    return replace(person, **changes)  # pyright: ignore[reportArgumentType]


def test_a_contact_is_cleaned_with_intakes_rules() -> None:
    lists = (*DEFAULT_LISTS, *PATIENT_LISTS)
    today = date(2026, 11, 26)
    person = clean_person(
        _person(
            first_name="  Testa ",
            dob="01/02/1950",
            mobile="1 (555) 010-0199",
            contact_methods=("TEXT",),
            address="1 Example Way",
            city="Faketown",
            state="tx",
            zip="75001",
            addresses=(Address(),),
        ),
        lists,
        today,
    )
    assert (person.first_name, person.dob, person.mobile, person.state, person.addresses) == (
        "Testa",
        "1950-01-02",
        "5550100199",
        "TX",
        (),
    )
    with pytest.raises(ValidationError, match="first and a last name"):
        clean_person(_person(last_name=" "), lists, today)
    with pytest.raises(ValidationError, match="in the future"):
        clean_person(_person(dob="2030-01-01"), lists, today)
    with pytest.raises(ValidationError, match="10-digit"):
        clean_person(_person(phone="12"), lists, today)
    with pytest.raises(ValidationError, match="mobile number is needed"):
        clean_person(_person(contact_methods=("TEXT",)), lists, today)
    with pytest.raises(ValidationError, match="5 or 9 digit ZIP"):
        clean_person(_person(address="1 Example Way"), lists, today)
    with pytest.raises(ValidationError, match="the gender"):
        clean_person(_person(gender="Q"), lists, today)
    with pytest.raises(ValidationError, match="before 1911"):
        check_birth("1900-01-01", today)
    assert parse_date("2/30/1950") == "" and parse_date("1950-1-2") == "1950-01-02"
    assert search_terms("Sampleton 01/02/1950").names == ("sampleton",)
    assert search_terms("Sampleton 01/02/1950").dob == "1950-01-02"


async def test_a_second_record_of_someone_is_given_back_unless_asked_for() -> None:
    rig = Rig()
    first = await rig.contacts.add(TENANT, USER, _person(phone="5550100100", legacy_id="L1"))
    assert first.contact is not None and first.duplicates == ()
    testa = first.contact
    assert (testa.source, testa.legacy_id, testa.created_by) == ("person", None, USER)
    # Same last name and date of birth, and the same first name: a likely duplicate.
    again = await rig.contacts.add(TENANT, USER, _person(first_name="TESTA"))
    assert again.contact is None and [p.id for p in again.duplicates] == [testa.id]
    # A phone in common is enough without the first name.
    by_phone = await rig.contacts.add(
        TENANT, USER, _person(first_name="Riley", mobile="5550100100")
    )
    assert [p.id for p in by_phone.duplicates] == [testa.id]
    # Another first name, no phone in common: not a duplicate.
    other = await rig.contacts.add(TENANT, USER, _person(first_name="Riley"))
    assert other.contact is not None
    forced = await rig.contacts.add(TENANT, USER, _person(), allow_duplicate=True)
    assert forced.contact is not None and len(rig.store.rows) == 3


async def test_contacts_are_searched_changed_and_deactivated() -> None:
    rig = Rig()
    testa = (await rig.contacts.add(TENANT, USER, _person())).contact
    riley = (await rig.contacts.add(TENANT, USER, _person(first_name="Riley", dob=""))).contact
    assert testa is not None and riley is not None
    found, total = await rig.contacts.search(TENANT, query="testa sampleton")
    assert ([p.id for p in found], total) == ([testa.id], 1)
    found, total = await rig.contacts.search(TENANT, query="1/2/1950")
    assert ([p.id for p in found], total) == ([testa.id], 1)
    assert (await rig.contacts.search(TENANT))[1] == 2
    changed = await rig.contacts.change(TENANT, USER, testa.id, _person(email="t@example.test"))
    assert (changed.email, changed.created_by, changed.source) == (
        "t@example.test",
        USER,
        "person",
    )
    await rig.contacts.set_active(TENANT, USER, riley.id, False)
    assert (await rig.contacts.search(TENANT))[1] == 1
    assert (await rig.contacts.search(TENANT, include_inactive=True))[1] == 2
    assert await rig.contacts.get(OTHER, testa.id) is None
    with pytest.raises(NotFoundError):
        await rig.contacts.change(OTHER, USER, testa.id, _person())


async def test_links_join_two_contacts_once_and_never_a_contact_to_itself() -> None:
    rig = Rig()
    testa = (await rig.contacts.add(TENANT, USER, _person())).contact
    riley = (await rig.contacts.add(TENANT, USER, _person(first_name="Riley", dob=""))).contact
    assert testa is not None and riley is not None
    link = await rig.contacts.add_link(TENANT, USER, testa.id, riley.id, "RP", "Pays the bills")
    assert (link.contact_id, link.linked_contact_id, link.kind) == (testa.id, riley.id, "RP")
    with pytest.raises(ConflictError):
        await rig.contacts.add_link(TENANT, USER, testa.id, riley.id, "RP")
    with pytest.raises(ValidationError, match="itself"):
        await rig.contacts.add_link(TENANT, USER, testa.id, testa.id, "EC")
    with pytest.raises(ValidationError, match="kind of link"):
        await rig.contacts.add_link(TENANT, USER, testa.id, riley.id, "ZZ")
    guardian = await rig.contacts.add_link(TENANT, USER, testa.id, riley.id, "GU")
    assert sorted(x.kind for x in await rig.contacts.links(TENANT, riley.id)) == ["GU", "RP"]
    changed = await rig.contacts.change_link(TENANT, testa.id, guardian.id, "EC", "Neighbour")
    assert (changed.kind, changed.notes) == ("EC", "Neighbour")
    await rig.contacts.remove_link(TENANT, testa.id, guardian.id)
    assert len(await rig.contacts.links(TENANT, testa.id)) == 1
    with pytest.raises(NotFoundError):
        await rig.contacts.remove_link(TENANT, testa.id, guardian.id)


async def test_a_merge_moves_links_and_the_profile_and_keeps_history() -> None:
    rig = Rig()
    kept = (await rig.contacts.add(TENANT, USER, _person())).contact
    twin = (await rig.contacts.add(TENANT, USER, _person(), allow_duplicate=True)).contact
    riley = (await rig.contacts.add(TENANT, USER, _person(first_name="Riley", dob=""))).contact
    assert kept is not None and twin is not None and riley is not None
    await rig.contacts.add_link(TENANT, USER, twin.id, riley.id, "EC")
    await rig.contacts.add_link(TENANT, USER, twin.id, kept.id, "OT")
    await rig.profiles.put(TENANT, USER, twin.id, PatientProfile(twin.id, TENANT, weight_lbs=180))

    with pytest.raises(ValidationError, match="itself"):
        await rig.contacts.merge(TENANT, USER, kept.id, kept.id)
    result = await rig.contacts.merge(TENANT, USER, kept.id, twin.id)
    assert result.id == kept.id
    stored = rig.store.rows[twin.id]
    assert (stored.merged_into, stored.active) == (kept.id, False)
    # A read of the merged record is the one kept; the merged one is not listed.
    assert (await rig.contacts.get(TENANT, twin.id)).id == kept.id  # pyright: ignore[reportOptionalMemberAccess]
    listed = (await rig.contacts.search(TENANT, include_inactive=True))[0]
    assert {p.id for p in listed} == {riley.id, kept.id}
    # The link to riley moved; the link between the two records went with the merge.
    assert [
        (x.contact_id, x.linked_contact_id) for x in await rig.contacts.links(TENANT, kept.id)
    ] == [(kept.id, riley.id)]
    profile = await rig.profiles.get(TENANT, twin.id)
    assert profile is not None and (profile.contact_id, profile.weight_lbs) == (kept.id, 180)
    [merge] = await rig.contacts.merges(TENANT, kept.id)
    assert (merge.kept_id, merge.merged_id, merge.merged_by) == (kept.id, twin.id, USER)
    assert rig.store.merge_rows[0][1].active is True
    assert rig.followers.told == [(kept.id, twin.id)]
    # A record merged already cannot be merged again, nor merged into.
    with pytest.raises(ConflictError):
        await rig.contacts.merge(TENANT, USER, riley.id, twin.id)
    with pytest.raises(ConflictError):
        await rig.contacts.merge(TENANT, USER, twin.id, riley.id)


async def test_the_patient_profile_keeps_what_another_module_holds() -> None:
    rig = Rig()
    testa = (await rig.contacts.add(TENANT, USER, _person())).contact
    assert testa is not None
    assert await rig.profiles.get(TENANT, testa.id) is None
    await rig.profiles.save(
        PatientProfile(testa.id, TENANT, member_id="ZZT 0001234", held={"payer_name": "Plan"})
    )
    put = await rig.profiles.put(
        TENANT, USER, testa.id, PatientProfile(testa.id, TENANT, height_ft=5, race="X")
    )
    assert (put.height_ft, put.member_id, dict(put.held)) == (
        5,
        "ZZT 0001234",
        {"payer_name": "Plan"},
    )
    assert await rig.profiles.with_member(TENANT, "zzt0001234") == [testa.id]
    with pytest.raises(ValidationError, match="the weight"):
        await rig.profiles.put(
            TENANT, USER, testa.id, PatientProfile(testa.id, TENANT, weight_lbs=0)
        )
    with pytest.raises(ValidationError, match="date of death"):
        await rig.profiles.put(
            TENANT, USER, testa.id, PatientProfile(testa.id, TENANT, death_date="1940-01-01")
        )
    with pytest.raises(NotFoundError):
        await rig.profiles.put(OTHER, USER, testa.id, PatientProfile(testa.id, OTHER))


async def test_the_old_screens_patient_details_are_cleaned_and_kept_with_the_profile() -> None:
    rig = Rig()
    testa = (await rig.contacts.add(TENANT, USER, _person())).contact
    assert testa is not None
    doctor = UUID("44444444-4444-4444-8444-444444444444")
    extras = PatientExtras(
        ssn="123-45-6789",
        legacy_ref=" OLD-77 ",
        patient_group="SLP",
        ordering_doctor_id=doctor,
        compliance_type="CPAP",
        compliance_setup_on="11/02/2026",
        expected_due_date="2027-02-01",
        scheduling_notes="  Mornings   only ",
        screening={"pregnant": "No", "": "dropped", "metal": ""},
    )
    put = await rig.profiles.put(
        TENANT, USER, testa.id, PatientProfile(testa.id, TENANT, member_id="M 1", extra=extras)
    )
    assert put.extra.ssn == "123456789"
    assert (put.extra.legacy_ref, put.extra.scheduling_notes) == ("OLD-77", "Mornings only")
    assert put.extra.compliance_setup_on == "2026-11-02"
    assert dict(put.extra.screening) == {"pregnant": "No"}
    assert put.member_id == "M 1"
    assert await rig.profile_store.with_legacy_ref(TENANT, "old77") == [testa.id]
    found, _total = await rig.contacts.search(TENANT, legacy_ref="OLD-77")
    assert [p.id for p in found] == [testa.id]
    kept = await rig.profiles.put(TENANT, USER, testa.id, PatientProfile(testa.id, TENANT))
    assert kept.member_id == "M 1"
    for wrong, match in (
        (PatientExtras(ssn="12345"), "SSN"),
        (PatientExtras(patient_group="ZZ"), "patient group"),
        (PatientExtras(compliance_setup_on="2027-01-01"), "future"),
        (PatientExtras(expected_due_date="1940-01-01"), "due date"),
    ):
        with pytest.raises(ValidationError, match=match):
            await rig.profiles.put(
                TENANT, USER, testa.id, PatientProfile(testa.id, TENANT, extra=wrong)
            )


async def test_a_link_keeps_how_the_linked_person_is_related() -> None:
    rig = Rig()
    rig.contacts = ContactService(
        rig.store,
        FixedLists((*DEFAULT_LISTS, *PATIENT_LISTS, RELATIONSHIPS)),
        profiles=rig.profile_store,
        now=lambda: NOW,
    )
    testa = (await rig.contacts.add(TENANT, USER, _person())).contact
    riley = (await rig.contacts.add(TENANT, USER, _person(first_name="Riley", dob=""))).contact
    assert testa is not None and riley is not None
    link = await rig.contacts.add_link(TENANT, USER, testa.id, riley.id, "EC", relationship="SO")
    assert link.relationship == "SO"
    kept = await rig.contacts.change_link(TENANT, testa.id, link.id, "RP", "")
    assert (kept.kind, kept.relationship) == ("RP", "SO")
    with pytest.raises(ValidationError, match="relationship"):
        await rig.contacts.change_link(TENANT, testa.id, link.id, "RP", "", "ZZ")


def test_an_address_keeps_its_own_time_zone() -> None:
    lists = (*PATIENT_LISTS, ZONES)
    person = _person(
        addresses=(Address("P", "1 Main St", "", "Austin", "TX", "78701", time_zone="CT"),)
    )
    assert clean_person(person, lists, date(2026, 11, 26)).addresses[0].time_zone == "CT"
    wrong = _person(
        addresses=(Address("P", "1 Main St", "", "Austin", "TX", "78701", time_zone="ZZ"),)
    )
    with pytest.raises(ValidationError, match="time zone"):
        clean_person(wrong, lists, date(2026, 11, 26))
