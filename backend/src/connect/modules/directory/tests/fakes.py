"""In-memory storage for directory tests, and for any module's tests that need a
directory (Intake's tests use it)."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import replace
from uuid import UUID

from connect.modules.directory.domain.entries import (
    Person,
    Place,
    person_matches,
    place_matches,
)
from connect.modules.directory.domain.groups import PlaceGroup, PlaceLink
from connect.modules.reference.domain.lists import ListDef


class MemoryDirectoryStore:
    def __init__(self) -> None:
        self.people_rows: dict[UUID, Person] = {}
        self.place_rows: dict[UUID, Place] = {}

    async def people(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Person], int]:
        found = sorted(
            (
                person
                for person in self.people_rows.values()
                if person.tenant_id == tenant_id
                and (include_inactive or person.active)
                and person_matches(person, query)
            ),
            key=lambda person: (person.last_name.casefold(), person.first_name.casefold()),
        )
        return found[offset : offset + limit], len(found)

    async def get_person(self, tenant_id: UUID, person_id: UUID) -> Person | None:
        person = self.people_rows.get(person_id)
        return person if person is not None and person.tenant_id == tenant_id else None

    async def people_like(
        self, tenant_id: UUID, *, npi: str, phone: str, fax: str
    ) -> builtins.list[Person]:
        return [
            person
            for person in self.people_rows.values()
            if person.tenant_id == tenant_id
            and (
                (npi and person.npi == npi)
                or (phone and person.phone == phone)
                or (fax and person.fax == fax)
            )
        ]

    async def add_person(self, person: Person) -> None:
        assert person.id not in self.people_rows
        assert not person.npi or all(
            p.npi != person.npi
            for p in self.people_rows.values()
            if p.tenant_id == person.tenant_id
        )
        self.people_rows[person.id] = person

    async def save_person(self, person: Person) -> None:
        self.people_rows[person.id] = person

    async def places(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Place], int]:
        found = sorted(
            (
                place
                for place in self.place_rows.values()
                if place.tenant_id == tenant_id
                and (include_inactive or place.active)
                and place_matches(place, query)
            ),
            key=lambda place: place.name.casefold(),
        )
        return found[offset : offset + limit], len(found)

    async def get_place(self, tenant_id: UUID, place_id: UUID) -> Place | None:
        place = self.place_rows.get(place_id)
        return place if place is not None and place.tenant_id == tenant_id else None

    async def places_like(
        self, tenant_id: UUID, *, npi: str, name: str, fax: str
    ) -> builtins.list[Place]:
        return [
            place
            for place in self.place_rows.values()
            if place.tenant_id == tenant_id
            and (
                (npi and place.npi == npi)
                or (name and place.name.casefold() == name.strip().casefold())
                or (fax and place.fax == fax)
            )
        ]

    async def add_place(self, place: Place) -> None:
        assert place.id not in self.place_rows
        self.place_rows[place.id] = place

    async def save_place(self, place: Place) -> None:
        self.place_rows[place.id] = place


class MemoryGroupStore:
    def __init__(self) -> None:
        self.group_rows: dict[UUID, PlaceGroup] = {}
        self.members: set[tuple[UUID, UUID]] = set()
        """(group id, place id)"""
        self.link_rows: dict[tuple[UUID, UUID], PlaceLink] = {}
        """By (person id, place id)."""

    async def groups(
        self, tenant_id: UUID, *, include_inactive: bool = False
    ) -> builtins.list[PlaceGroup]:
        return sorted(
            (
                replace(group, place_count=sum(1 for g, _ in self.members if g == group.id))
                for group in self.group_rows.values()
                if group.tenant_id == tenant_id and (include_inactive or group.active)
            ),
            key=lambda group: group.name.casefold(),
        )

    async def get_group(self, tenant_id: UUID, group_id: UUID) -> PlaceGroup | None:
        group = self.group_rows.get(group_id)
        return group if group is not None and group.tenant_id == tenant_id else None

    async def add_group(self, group: PlaceGroup) -> None:
        assert group.id not in self.group_rows
        self.group_rows[group.id] = group

    async def save_group(self, group: PlaceGroup) -> None:
        self.group_rows[group.id] = group

    async def group_places(self, tenant_id: UUID, group_id: UUID) -> builtins.list[UUID]:
        return [place for group, place in self.members if group == group_id]

    async def place_groups(self, tenant_id: UUID, place_id: UUID) -> builtins.list[UUID]:
        return [group for group, place in self.members if place == place_id]

    async def add_to_group(self, tenant_id: UUID, group_id: UUID, place_id: UUID) -> bool:
        new = (group_id, place_id) not in self.members
        self.members.add((group_id, place_id))
        return new

    async def remove_from_group(self, tenant_id: UUID, group_id: UUID, place_id: UUID) -> bool:
        there = (group_id, place_id) in self.members
        self.members.discard((group_id, place_id))
        return there

    async def links(
        self,
        tenant_id: UUID,
        *,
        person_id: UUID | None = None,
        place_id: UUID | None = None,
    ) -> builtins.list[PlaceLink]:
        return [
            link
            for link in self.link_rows.values()
            if link.tenant_id == tenant_id
            and (person_id is None or link.person_id == person_id)
            and (place_id is None or link.place_id == place_id)
        ]

    async def save_link(self, link: PlaceLink) -> None:
        if link.main:
            assert not any(
                other.main and other.person_id == link.person_id and other.place_id != link.place_id
                for other in self.link_rows.values()
            ), "one main place per doctor"
        self.link_rows[(link.person_id, link.place_id)] = link

    async def remove_link(self, tenant_id: UUID, person_id: UUID, place_id: UUID) -> bool:
        return self.link_rows.pop((person_id, place_id), None) is not None


class EveryoneIsAMember:
    """Members: the given people belong to every organization."""

    def __init__(self, *people: UUID) -> None:
        self.people = frozenset(people)

    async def is_member(self, tenant_id: UUID, user_id: UUID) -> bool:
        return user_id in self.people


class FixedLists:
    """The same lists for every client."""

    def __init__(self, lists: Sequence[ListDef]) -> None:
        self.lists = tuple(lists)

    async def current(self, tenant_id: UUID) -> tuple[ListDef, ...]:
        return self.lists
