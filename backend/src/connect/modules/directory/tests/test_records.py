"""The directory's final parity rows with storage in memory: contact preference, Medicaid
ids, working hours, the marketing rep, facility groups, doctor-to-place links, the NPI
registry search and "add from a result", and the PECOS check. The registry and PECOS are
local fakes: nothing goes outside. All names and numbers are invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import httpx
import pytest

from connect.integrations.npi.fake import FakeEnrollment, FakeNpiRegistry
from connect.integrations.npi.nppes import NppesRegistry, listings_of, search_params
from connect.integrations.ports import NpiListing, NpiSearchQuery, OutsideSystemError
from connect.modules.directory.application.groups import GroupService
from connect.modules.directory.application.registry import RegistryService, clean_query
from connect.modules.directory.application.service import DirectoryService
from connect.modules.directory.domain.entries import Person, Place, WorkingSpan, clean_hours
from connect.modules.directory.domain.lists import DEFAULT_LISTS
from connect.modules.directory.tests.fakes import (
    EveryoneIsAMember,
    FixedLists,
    MemoryDirectoryStore,
    MemoryGroupStore,
)
from connect.modules.reference.domain.lists import ListDef, options_from
from connect.platform.common.errors import (
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
REP = UUID("44444444-4444-4444-8444-444444444444")
STRANGER = UUID("55555555-5555-4555-8555-555555555555")
NOW = datetime(2026, 12, 3, tzinfo=UTC)
STATES = ListDef("intake", "us_state", "State", "Patient", options_from("TX=Texas; VA=Virginia"))
SPECIALTIES = ListDef(
    "directory", "speciality", "Speciality", "Doctor", options_from("SLEEP=Sleep Medicine")
)
LISTS = (*(d for d in DEFAULT_LISTS if d.key != "speciality"), SPECIALTIES, STATES)


class Rig:
    def __init__(
        self,
        registry: FakeNpiRegistry | None = None,
        enrollment: FakeEnrollment | None = None,
    ) -> None:
        self.store = MemoryDirectoryStore()
        self.links = MemoryGroupStore()
        self.directory = DirectoryService(
            self.store, FixedLists(LISTS), now=lambda: NOW, members=EveryoneIsAMember(USER, REP)
        )
        self.groups = GroupService(self.directory, self.links, now=lambda: NOW)
        self.registry_fake = registry or FakeNpiRegistry()
        self.enrollment_fake = enrollment or FakeEnrollment()
        self.registry = RegistryService(
            self.directory,
            search=self.registry_fake,
            enrollment=self.enrollment_fake,
            now=lambda: NOW,
        )

    async def person(self, **changes: object) -> Person:
        person = Person(UUID(int=0), TENANT, "Riley", "Fixture", NOW, NOW)
        return await self.directory.add_person(
            TENANT,
            USER,
            replace(person, **changes),  # pyright: ignore[reportArgumentType]
        )

    async def place(self, name: str = "Sample Sleep Center", **changes: object) -> Place:
        place = Place(UUID(int=0), TENANT, name, NOW, NOW)
        return await self.directory.add_place(
            TENANT,
            USER,
            replace(place, **changes),  # pyright: ignore[reportArgumentType]
        )


# ---- fields on the record ---------------------------------------------------------------


async def test_contact_preference_needs_the_number_or_address_it_names() -> None:
    rig = Rig()
    with pytest.raises(ValidationError, match="add the fax number"):
        await rig.person(contact_preference="F")
    with pytest.raises(ValidationError, match="add the email address"):
        await rig.place(contact_preference="E", fax="5550100151")
    with pytest.raises(ValidationError, match="from the list"):
        await rig.person(contact_preference="PIGEON")
    riley = await rig.person(contact_preference="B", fax="5550100199", email="o@example.test")
    assert riley.contact_preference == "B"
    center = await rig.place(contact_preference="E", email="desk@example.test")
    assert (center.contact_preference, center.email) == ("E", "desk@example.test")


async def test_medicaid_ids_and_working_hours_are_cleaned() -> None:
    rig = Rig()
    hours = (WorkingSpan(4, "13:00", "17:00"), WorkingSpan(0, "08:00", "12:00"))
    riley = await rig.person(medicaid_id=" ab-1234 ", medicaid_state="tx", working_hours=hours)
    assert (riley.medicaid_id, riley.medicaid_state) == ("AB-1234", "TX")
    assert [span.label for span in riley.working_hours] == [
        "Monday 08:00 to 12:00",
        "Friday 13:00 to 17:00",
    ]
    with pytest.raises(ValidationError, match="letters, digits"):
        await rig.place(medicaid_id="no/slashes")
    with pytest.raises(ValidationError, match="HH:MM"):
        clean_hours([WorkingSpan(0, "8am", "12:00")])
    with pytest.raises(ValidationError, match="open before it closes"):
        clean_hours([WorkingSpan(1, "12:00", "08:00")])
    with pytest.raises(ValidationError, match="overlap"):
        clean_hours([WorkingSpan(2, "08:00", "12:00"), WorkingSpan(2, "11:00", "13:00")])
    lunch = clean_hours([WorkingSpan(2, "13:00", "17:00"), WorkingSpan(2, "08:00", "12:00")])
    assert [span.opens for span in lunch] == ["08:00", "13:00"]


async def test_a_rep_must_be_one_of_the_people_and_a_rep_who_left_does_not_block_saving() -> None:
    rig = Rig()
    with pytest.raises(ValidationError, match="your organization's people"):
        await rig.person(rep_user_id=STRANGER)
    riley = await rig.person(rep_user_id=REP)
    assert riley.rep_user_id == REP
    # The rep leaves: changing something else still saves, the rep kept.
    rig.directory = DirectoryService(
        rig.store, FixedLists(LISTS), now=lambda: NOW, members=EveryoneIsAMember(USER)
    )
    changed = await rig.directory.change_person(TENANT, USER, riley.id, replace(riley, city="X"))
    assert (changed.city, changed.rep_user_id) == ("X", REP)
    with pytest.raises(ValidationError):
        await rig.directory.change_person(
            TENANT, USER, riley.id, replace(riley, rep_user_id=STRANGER)
        )
    center = await rig.place(rep_user_id=None)
    assert center.rep_user_id is None


# ---- groups and links -------------------------------------------------------------------


async def test_facility_groups_hold_many_places_and_a_place_many_groups() -> None:
    rig = Rig()
    north = await rig.groups.add_group(TENANT, USER, "  North   system ")
    assert north.name == "North system"
    with pytest.raises(ValidationError, match="already a group"):
        await rig.groups.add_group(TENANT, USER, "north SYSTEM")
    rep_group = await rig.groups.add_group(TENANT, USER, "Rep A homes")
    center = await rig.place()
    lab = await rig.place("Example Lab")
    for group in (north, rep_group):
        await rig.groups.add_to_group(TENANT, group.id, center.id)
    await rig.groups.add_to_group(TENANT, north.id, lab.id)
    await rig.groups.add_to_group(TENANT, north.id, lab.id)  # twice is once
    assert [p.name for p in await rig.groups.group_places(TENANT, north.id)] == [
        "Example Lab",
        "Sample Sleep Center",
    ]
    assert {g.name for g in await rig.groups.place_groups(TENANT, center.id)} == {
        "North system",
        "Rep A homes",
    }
    counts = {g.name: g.place_count for g in await rig.groups.groups(TENANT)}
    assert counts == {"North system": 2, "Rep A homes": 1}
    await rig.groups.remove_from_group(TENANT, north.id, lab.id)
    with pytest.raises(NotFoundError):
        await rig.groups.remove_from_group(TENANT, north.id, lab.id)
    # A deactivated group keeps its places, is not offered, and takes no new place.
    await rig.groups.set_group_active(TENANT, USER, rep_group.id, False)
    assert [g.name for g in await rig.groups.groups(TENANT)] == ["North system"]
    with pytest.raises(ValidationError, match="reactivate"):
        await rig.groups.add_to_group(TENANT, rep_group.id, lab.id)
    assert len(await rig.groups.group_places(TENANT, rep_group.id)) == 1


async def test_a_doctor_works_at_many_places_with_one_main_place() -> None:
    rig = Rig()
    riley = await rig.person()
    sam = await rig.person(first_name="Sam", last_name="Dummy")
    center = await rig.place()
    lab = await rig.place("Example Lab")
    await rig.groups.link(TENANT, USER, riley.id, center.id, main=True, note=" Tuesdays ")
    await rig.groups.link(TENANT, USER, riley.id, lab.id)
    await rig.groups.link(TENANT, USER, sam.id, center.id)
    places = await rig.groups.person_places(TENANT, riley.id)
    assert [(p.place.name, p.link.main, p.link.note) for p in places] == [
        ("Sample Sleep Center", True, "Tuesdays"),
        ("Example Lab", False, ""),
    ]
    # Marking another main place unmarks the first.
    await rig.groups.link(TENANT, USER, riley.id, lab.id, main=True)
    places = await rig.groups.person_places(TENANT, riley.id)
    assert [(p.place.name, p.link.main) for p in places] == [
        ("Example Lab", True),
        ("Sample Sleep Center", False),
    ]
    people = await rig.groups.place_people(TENANT, center.id)
    assert [p.person.last_name for p in people] == ["Dummy", "Fixture"]
    await rig.groups.unlink(TENANT, sam.id, center.id)
    with pytest.raises(NotFoundError):
        await rig.groups.unlink(TENANT, sam.id, center.id)
    # A deactivated place takes no new doctor.
    await rig.directory.set_place_active(TENANT, USER, center.id, False)
    with pytest.raises(ValidationError, match="reactivate"):
        await rig.groups.link(TENANT, USER, sam.id, center.id)


# ---- NPI registry -------------------------------------------------------------------------


async def test_a_registry_search_marks_what_is_already_in_the_directory() -> None:
    rig = Rig()
    pat = await rig.person(first_name="Pat", last_name="Exampleson", npi="1999999984")
    found = await rig.registry.search(TENANT, NpiSearchQuery(city="Faketown"))
    by_npi = {item.listing.npi: item for item in found}
    assert by_npi["1999999984"].person_id == pat.id
    assert by_npi["1999999992"].place_id is None and not by_npi["1999999992"].listing.individual
    # Only what was typed went out.
    assert rig.registry_fake.asked[-1].city == "Faketown"


def test_a_search_needs_more_than_a_state() -> None:
    with pytest.raises(ValidationError, match="NPI, name"):
        clean_query(NpiSearchQuery(state="TX"))
    with pytest.raises(ValidationError, match="two letters"):
        clean_query(NpiSearchQuery(last_name="E*"))
    with pytest.raises(ValidationError, match="10 digits"):
        clean_query(NpiSearchQuery(number="123"))
    assert clean_query(NpiSearchQuery(last_name=" Ex* ", state="tx", limit=999)).limit == 200


async def test_adding_a_result_creates_one_entry_per_npi_and_then_updates_it() -> None:
    rig = Rig()
    added = await rig.registry.add(TENANT, USER, "1999999984")
    assert added.created and added.kind == "person" and added.person is not None
    pat = added.person
    assert (pat.first_name, pat.last_name, pat.credential, pat.specialty) == (
        "Pat",
        "Exampleson",
        "MD",
        "SLEEP",
    )
    assert (pat.fax, pat.state, pat.zip, pat.city) == ("5550100199", "TX", "75001", "Faketown")
    # Someone adds what the registry does not know; adding again updates, keeps it, one entry.
    await rig.directory.change_person(TENANT, USER, pat.id, replace(pat, email="pat@example.test"))
    again = await rig.registry.add(TENANT, USER, "1999999984")
    assert not again.created and again.person is not None
    assert (again.person.id, again.person.email) == (pat.id, "pat@example.test")
    assert (await rig.directory.people(TENANT))[1] == 1
    # An organization becomes a place.
    place = await rig.registry.add(TENANT, USER, "1999999992")
    assert place.kind == "place" and place.place is not None
    assert place.place.name == "Sample Sleep Center"
    with pytest.raises(NotFoundError):
        await rig.registry.add(TENANT, USER, "1999999968")
    with pytest.raises(ValidationError):
        await rig.registry.add(TENANT, USER, "1234")


async def test_the_registry_switched_off_says_not_set_up() -> None:
    rig = Rig()
    off = RegistryService(rig.directory, search=None, enrollment=None)
    assert not off.search_ready and not off.pecos_ready
    with pytest.raises(ServiceUnavailableError, match="not set up"):
        await off.search(TENANT, NpiSearchQuery(last_name="Exampleson"))
    down = RegistryService(rig.directory, search=FakeNpiRegistry(down=True), enrollment=None)
    with pytest.raises(ServiceUnavailableError, match="not set up"):
        await down.search(TENANT, NpiSearchQuery(last_name="Exampleson"))


# ---- PECOS ------------------------------------------------------------------------------


async def test_pecos_is_checked_by_npi_and_kept_until_the_npi_changes() -> None:
    rig = Rig()
    pat = await rig.person(npi="1999999984")
    sam = await rig.person(first_name="Sam", last_name="Dummy", npi="1999999976")
    nobody = await rig.person(first_name="No", last_name="Number")
    checked = await rig.registry.check_pecos(TENANT, pat.id)
    assert (checked.pecos_enrolled, checked.pecos_checked_at) == (True, NOW)
    assert (await rig.registry.check_pecos(TENANT, sam.id)).pecos_enrolled is False
    assert rig.enrollment_fake.asked == ["1999999984", "1999999976"]
    with pytest.raises(ValidationError, match="NPI first"):
        await rig.registry.check_pecos(TENANT, nobody.id)
    kept = await rig.directory.change_person(TENANT, USER, pat.id, replace(checked, city="Y"))
    assert kept.pecos_enrolled is True
    moved = await rig.directory.change_person(TENANT, USER, pat.id, replace(kept, npi="1999999950"))
    assert (moved.pecos_enrolled, moved.pecos_checked_at) == (None, None)
    off = RegistryService(rig.directory, search=None, enrollment=None)
    with pytest.raises(ServiceUnavailableError, match="PECOS is not set up"):
        await off.check_pecos(TENANT, pat.id)


# ---- the NPPES adapter, against a stand-in transport ------------------------------------


ANSWER = {
    "result_count": 2,
    "results": [
        {
            "number": "1999999984",
            "enumeration_type": "NPI-1",
            "basic": {"first_name": "PAT", "last_name": "EXAMPLESON", "credential": "M.D."},
            "addresses": [
                {"address_purpose": "MAILING", "address_1": "PO BOX 1", "city": "ELSEWHERE"},
                {
                    "address_purpose": "LOCATION",
                    "address_1": "100 SAMPLE WAY",
                    "city": "FAKETOWN",
                    "state": "TX",
                    "postal_code": "750011234",
                    "telephone_number": "555-010-0142",
                    "fax_number": "555-010-0199",
                },
            ],
            "taxonomies": [
                {"desc": "Internal Medicine", "primary": False},
                {"desc": "Sleep Medicine", "primary": True},
            ],
        },
        {"number": "bad"},
    ],
}


def test_the_nppes_adapter_reads_the_practice_location_and_primary_taxonomy() -> None:
    (only,) = listings_of(ANSWER)
    assert only == NpiListing(
        npi="1999999984",
        individual=True,
        first_name="Pat",
        last_name="Exampleson",
        credential="MD",
        line1="100 Sample Way",
        city="Faketown",
        state="TX",
        postal_code="750011234",
        phone="5550100142",
        fax="5550100199",
        taxonomy="Sleep Medicine",
    )
    with pytest.raises(OutsideSystemError, match="more than a state"):
        listings_of({"Errors": [{"description": "Needs more than a state"}]})


def test_the_nppes_adapter_sends_only_the_search_typed() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=ANSWER)

    registry = NppesRegistry(
        "https://registry.example.test/api/", transport=httpx.MockTransport(answer)
    )
    found = registry.search(NpiSearchQuery(last_name="Exampleson", state="tx", kind="person"))
    assert [item.npi for item in found] == ["1999999984"]
    assert dict(seen[0].url.params) == {
        "version": "2.1",
        "last_name": "Exampleson",
        "state": "TX",
        "enumeration_type": "NPI-1",
        "limit": "50",
    }
    assert (
        search_params(NpiSearchQuery(kind="place", postal_code="75001-1234"))["enumeration_type"]
        == "NPI-2"
    )
