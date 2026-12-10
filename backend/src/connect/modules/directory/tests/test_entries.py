"""The directory's rules, moved from Intake unchanged: the NPI check, a name as a fax
writes it, finding an entry from a document, refusing a second entry, and the search.
All names and numbers are invented; 1234567893 is the sample NPI CMS publishes."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pytest

from connect.modules.directory.domain.entries import (
    Person,
    Place,
    clean_npi,
    clean_person,
    clean_place,
    find_person,
    find_place,
    npi_valid,
    person_duplicate,
    person_matches,
    phone_digits,
    place_duplicate,
    place_matches,
    split_name,
    words,
)
from connect.modules.directory.domain.lists import DEFAULT_LISTS
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
NOW = datetime(2026, 11, 26, tzinfo=UTC)
NPI = "1999999984"


def _person(**changes: object) -> Person:
    person = Person(
        id=UUID(int=7),
        tenant_id=TENANT,
        first_name="Pat",
        last_name="Exampleson",
        created_at=NOW,
        updated_at=NOW,
        npi=NPI,
        fax="5550100199",
    )
    return replace(person, **changes)  # pyright: ignore[reportArgumentType]


def _place(**changes: object) -> Place:
    place = Place(
        id=UUID(int=8), tenant_id=TENANT, name="Sample Sleep Center", created_at=NOW, updated_at=NOW
    )
    return replace(place, **changes)  # pyright: ignore[reportArgumentType]


def test_the_npi_check_digit() -> None:
    for valid in ("1234567893", NPI, "1245319599"):
        assert npi_valid(valid), valid
    for invalid in ("1234567890", "1234567894", "123456789", "12345678930", "12345678a3", ""):
        assert not npi_valid(invalid), invalid
    assert clean_npi(" 123-456-7893 ") == "1234567893"
    assert clean_npi("") == ""
    with pytest.raises(ValidationError, match="check digit"):
        clean_npi("1234567890")
    with pytest.raises(ValidationError, match="10 digits"):
        clean_npi("12345")


def test_the_text_helpers_match_the_ones_intake_used() -> None:
    assert words("  Sample, SLEEP-center. ") == "sample sleep center"
    assert phone_digits("+1 (555) 010-0199") == "5550100199"
    assert phone_digits("555-0199") == ""


def test_a_name_as_a_fax_writes_it() -> None:
    assert split_name("Dr. Pat Exampleson") == ("Pat", "Exampleson", "")
    assert split_name("Sam Dummy, DO") == ("Sam", "Dummy", "DO")
    assert split_name("Lee J. Mockingham M.D.") == ("Lee J.", "Mockingham", "MD")
    assert split_name("Exampleson") == ("", "Exampleson", "")


def test_the_npi_comes_first_then_the_name_with_a_number() -> None:
    by_npi = _person(id=UUID(int=1), first_name="Other", fax="5550100111")
    by_name = _person(id=UUID(int=2), npi="", phone="5550100142")
    found = find_person([by_name, by_npi], npi=NPI, name="Pat Exampleson", phone="", fax="")
    assert found is not None and (found.person.id, found.by) == (by_npi.id, "npi")
    assert found.doctor is found.person

    # Without the NPI in the directory, the same name and the same phone or fax finds one.
    found = find_person(
        [by_name], npi=NPI, name="Dr. Pat Exampleson MD", phone="5550100142", fax=""
    )
    assert found is not None and (found.person.id, found.by) == (by_name.id, "name")
    # The same name alone is not enough, and a person with another NPI is someone else.
    assert find_person([by_name], npi="", name="Pat Exampleson", phone="", fax="") is None
    other_npi = _person(npi="1234567893", phone="5550100142")
    assert (
        find_person([other_npi], npi="", name="Pat Exampleson", phone="5550100142", fax="") is None
    )
    # An active entry wins over an inactive one.
    old = _person(id=UUID(int=3), npi="", phone="5550100142", active=False)
    found = find_person([old, by_name], npi="", name="Pat Exampleson", phone="5550100142", fax="")
    assert found is not None and found.person.id == by_name.id


def test_a_place_is_found_by_npi_or_its_exact_name() -> None:
    center = _place(npi="1234567893")
    assert find_place([center], npi="1234567893", name="Something else") is not None
    found = find_place([_place()], npi="", name="sample sleep center.")
    assert found is not None and found.by == "name" and found.facility is found.place
    assert find_place([_place()], npi="", name="Sample Sleep") is None


def test_the_same_person_twice_is_refused_naming_the_entry() -> None:
    there = _person()
    with pytest.raises(ConflictError, match=r"Pat Exampleson \(NPI 1999999984\) is already"):
        person_duplicate(_person(id=UUID(int=9)), [there])
    no_npi = _person(npi="")
    with pytest.raises(ConflictError, match="same fax number"):
        person_duplicate(_person(id=UUID(int=9), npi=""), [no_npi])
    person_duplicate(_person(id=UUID(int=9), npi="", fax="5550100111"), [no_npi])
    person_duplicate(there, [there])  # saving an entry again is not a duplicate


def test_the_same_place_twice_is_refused() -> None:
    there = _place(npi="1234567893", fax="5550100400")
    with pytest.raises(ConflictError, match="NPI 1234567893"):
        place_duplicate(_place(id=UUID(int=9), npi="1234567893"), [there])
    no_npi = _place(fax="5550100400")
    with pytest.raises(ConflictError, match="same fax number"):
        place_duplicate(
            _place(id=UUID(int=9), name="SAMPLE sleep center", fax="5550100400"), [no_npi]
        )


def test_fields_are_checked_against_the_lists() -> None:
    cleaned = clean_person(
        _person(credential="MD", phone="(555) 010-0300", zip="750011234"), DEFAULT_LISTS
    )
    assert (cleaned.credential, cleaned.phone, cleaned.zip) == ("MD", "5550100300", "75001-1234")
    with pytest.raises(ValidationError, match="credential"):
        clean_person(_person(credential="XYZ"), DEFAULT_LISTS)
    with pytest.raises(ValidationError, match="first and a last name"):
        clean_person(_person(first_name=" "), DEFAULT_LISTS)
    # The state list is Intake's; without it a state is refused, as before.
    with pytest.raises(ValidationError, match="state"):
        clean_person(_person(state="TX"), DEFAULT_LISTS)
    assert clean_place(_place(kind="SLEEP"), DEFAULT_LISTS).kind == "SLEEP"
    with pytest.raises(ValidationError, match="facility type"):
        clean_place(_place(kind="NOPE"), DEFAULT_LISTS)
    with pytest.raises(ValidationError, match="needs a name"):
        clean_place(_place(name=""), DEFAULT_LISTS)
    quoted = clean_place(_place(emergency_services=True, price_cents=12500), DEFAULT_LISTS)
    assert (quoted.emergency_services, quoted.price_cents) == (True, 12500)
    with pytest.raises(ValidationError, match="quoted price"):
        clean_place(_place(price_cents=-1), DEFAULT_LISTS)


def test_the_search_finds_by_words_or_by_digits() -> None:
    riley = _person(first_name="Riley", last_name="Fixture", city="Faketown", phone="5550100300")
    assert person_matches(riley, "riley fake")
    assert person_matches(riley, "010-0300")
    assert not person_matches(riley, "nobody")
    assert place_matches(_place(), "sleep") and not place_matches(_place(), "5550100")
