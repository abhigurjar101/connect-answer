"""The directory's use cases with storage in memory: adding, searching, changing,
deactivating and reactivating people and places, what an AI employee records, and that
one client never sees another's entries. All names and numbers are invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pytest

from connect.modules.directory.application.service import DirectoryService
from connect.modules.directory.domain.entries import Person, Place
from connect.modules.directory.domain.lists import DEFAULT_LISTS
from connect.modules.directory.tests.fakes import FixedLists, MemoryDirectoryStore
from connect.modules.reference.domain.lists import ListDef, options_from
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 11, 26, tzinfo=UTC)
NPI = "1999999984"
STATES = ListDef("intake", "us_state", "State", "Patient", options_from("TX=Texas; VA=Virginia"))


def _service() -> tuple[DirectoryService, MemoryDirectoryStore]:
    store = MemoryDirectoryStore()
    return DirectoryService(store, FixedLists((*DEFAULT_LISTS, STATES)), now=lambda: NOW), store


def _person(**changes: object) -> Person:
    person = Person(UUID(int=0), TENANT, "Riley", "Fixture", NOW, NOW, city="Faketown")
    return replace(person, **changes)  # pyright: ignore[reportArgumentType]


def _place(**changes: object) -> Place:
    place = Place(UUID(int=0), TENANT, "Sample Sleep Center", NOW, NOW)
    return replace(place, **changes)  # pyright: ignore[reportArgumentType]


async def test_people_are_added_searched_changed_and_deactivated() -> None:
    service, store = _service()
    riley = await service.add_person(
        TENANT,
        USER,
        _person(npi="123 456 7893", phone="(555) 010-0300", state="tx", legacy_id="X1"),
    )
    assert (riley.npi, riley.phone, riley.state) == ("1234567893", "5550100300", "TX")
    assert (riley.source, riley.created_by, riley.active, riley.legacy_id) == (
        "person",
        USER,
        True,
        None,
    )
    pat = await service.add_person(TENANT, USER, _person(first_name="Pat", last_name="Exampleson"))
    assert [p.last_name for p in (await service.people(TENANT))[0]] == ["Exampleson", "Fixture"]
    assert (await service.people(TENANT, query="010-0300"))[1] == 1
    page, total = await service.people(TENANT, limit=1, offset=1)
    assert ([p.last_name for p in page], total) == (["Fixture"], 2)
    # Paging is kept within bounds.
    assert len((await service.people(TENANT, limit=0, offset=-5))[0]) == 1

    with pytest.raises(ConflictError, match=r"Riley Fixture \(NPI 1234567893\) is already"):
        await service.add_person(TENANT, USER, _person(last_name="Other", npi="1234567893"))
    with pytest.raises(ValidationError, match="state"):
        await service.add_person(TENANT, USER, _person(last_name="Other", state="ZZ"))

    changed = await service.change_person(TENANT, USER, riley.id, replace(riley, city="Mocksville"))
    assert (changed.city, changed.created_by, changed.created_at) == ("Mocksville", USER, NOW)
    with pytest.raises(ConflictError):
        await service.change_person(TENANT, USER, pat.id, replace(pat, npi="1234567893"))

    off = await service.set_person_active(TENANT, USER, riley.id, False)
    assert off.active is False
    assert [p.last_name for p in (await service.people(TENANT))[0]] == ["Exampleson"]
    assert (await service.people(TENANT, include_inactive=True))[1] == 2
    # Changing an inactive entry keeps it inactive.
    assert not (await service.change_person(TENANT, USER, riley.id, riley)).active
    assert (await service.set_person_active(TENANT, USER, riley.id, True)).active
    assert len(store.people_rows) == 2
    with pytest.raises(NotFoundError, match="doctor is not in the directory"):
        await service.set_person_active(TENANT, USER, UUID(int=99), False)


async def test_what_an_ai_employee_records_and_the_numbers_a_person_confirms() -> None:
    service, store = _service()
    found = _person(id=UUID(int=5), npi=NPI, source="intake")
    await service.record_person(found)
    assert store.people_rows[found.id].source == "intake"
    assert await service.people_like(TENANT, npi=NPI, phone="", fax="") == [found]
    updated = await service.update_numbers(TENANT, USER, found.id, phone="", fax="5550100199")
    assert (updated.fax, updated.phone, updated.updated_by) == ("5550100199", "", USER)
    place = _place(id=UUID(int=6), npi="1234567893", source="intake")
    await service.record_place(place)
    assert await service.place(TENANT, place.id) == place


async def test_places_are_kept_the_same_way() -> None:
    service, _store = _service()
    center = await service.add_place(TENANT, USER, _place(kind="SLEEP", fax="5550100400"))
    with pytest.raises(ValidationError, match="facility type"):
        await service.add_place(TENANT, USER, _place(kind="NOT_A_TYPE"))
    with pytest.raises(ConflictError, match="same fax number"):
        await service.add_place(TENANT, USER, _place(name="SAMPLE sleep center", fax="5550100400"))
    renamed = await service.change_place(TENANT, USER, center.id, replace(center, city="Faketown"))
    assert renamed.city == "Faketown"
    await service.set_place_active(TENANT, USER, center.id, False)
    assert (await service.places(TENANT))[1] == 0
    assert (await service.places(TENANT, query="sleep", include_inactive=True))[1] == 1
    assert (await service.set_place_active(TENANT, USER, center.id, True)).active
    with pytest.raises(NotFoundError, match="facility is not in the directory"):
        await service.change_place(TENANT, USER, UUID(int=99), center)


async def test_one_client_never_sees_another_clients_entries() -> None:
    service, _store = _service()
    riley = await service.add_person(TENANT, USER, _person(npi="1234567893"))
    assert await service.person(OTHER, riley.id) is None
    assert (await service.people(OTHER))[1] == 0
    assert await service.people_like(OTHER, npi="1234567893", phone="", fax="") == []
    # The same NPI is fine in another organization's directory.
    other = await service.add_person(OTHER, USER, _person(npi="1234567893"))
    assert other.tenant_id == OTHER
    with pytest.raises(NotFoundError):
        await service.change_person(OTHER, USER, riley.id, riley)
