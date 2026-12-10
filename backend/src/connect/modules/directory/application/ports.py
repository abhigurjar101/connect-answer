"""What the directory use cases need from storage and from the lists of values."""

from __future__ import annotations

import builtins
from typing import Protocol
from uuid import UUID

from connect.modules.directory.domain.entries import Person, Place
from connect.modules.directory.domain.groups import PlaceGroup, PlaceLink
from connect.modules.reference.domain.lists import ListDef


class DirectoryStore(Protocol):
    """One client's outside people and places. Every call names the tenant."""

    async def people(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Person], int]:
        """One page, by last then first name, and how many fit the search in all."""
        ...

    async def get_person(self, tenant_id: UUID, person_id: UUID) -> Person | None: ...

    async def people_like(
        self, tenant_id: UUID, *, npi: str, phone: str, fax: str
    ) -> builtins.list[Person]:
        """Everyone with this NPI, phone or fax: the candidates a match is chosen from."""
        ...

    async def add_person(self, person: Person) -> None: ...

    async def save_person(self, person: Person) -> None: ...

    async def places(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Place], int]: ...

    async def get_place(self, tenant_id: UUID, place_id: UUID) -> Place | None: ...

    async def places_like(
        self, tenant_id: UUID, *, npi: str, name: str, fax: str
    ) -> builtins.list[Place]: ...

    async def add_place(self, place: Place) -> None: ...

    async def save_place(self, place: Place) -> None: ...


class ListSource(Protocol):
    """The lists of values the directory checks fields against, with this client's own
    values. The host wires `reference` here."""

    async def current(self, tenant_id: UUID) -> tuple[ListDef, ...]: ...


class GroupStore(Protocol):
    """One client's facility groups and the links between its doctors and places."""

    async def groups(
        self, tenant_id: UUID, *, include_inactive: bool = False
    ) -> builtins.list[PlaceGroup]:
        """By name, each with how many places are in it."""
        ...

    async def get_group(self, tenant_id: UUID, group_id: UUID) -> PlaceGroup | None: ...

    async def add_group(self, group: PlaceGroup) -> None: ...

    async def save_group(self, group: PlaceGroup) -> None: ...

    async def group_places(self, tenant_id: UUID, group_id: UUID) -> builtins.list[UUID]: ...

    async def place_groups(self, tenant_id: UUID, place_id: UUID) -> builtins.list[UUID]: ...

    async def add_to_group(self, tenant_id: UUID, group_id: UUID, place_id: UUID) -> bool:
        """False when the place was already in it."""
        ...

    async def remove_from_group(self, tenant_id: UUID, group_id: UUID, place_id: UUID) -> bool:
        """False when the place was not in it."""
        ...

    async def links(
        self,
        tenant_id: UUID,
        *,
        person_id: UUID | None = None,
        place_id: UUID | None = None,
    ) -> builtins.list[PlaceLink]:
        """A doctor's links, or a place's."""
        ...

    async def save_link(self, link: PlaceLink) -> None:
        """Adds the link, or changes the one already there for the same two entries."""
        ...

    async def remove_link(self, tenant_id: UUID, person_id: UUID, place_id: UUID) -> bool: ...


class Members(Protocol):
    """Whether someone is one of the organization's people (a rep must be), asked of
    `tenants` by the host."""

    async def is_member(self, tenant_id: UUID, user_id: UUID) -> bool: ...
