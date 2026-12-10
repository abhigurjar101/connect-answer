"""Facility groups and doctor-to-facility links: their use cases.

Who may do it is decided before the call, by the route's permission. Nothing is deleted
but a link or a group membership, which only says two entries no longer belong together.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from connect.modules.directory.application.ports import GroupStore
from connect.modules.directory.application.service import DirectoryService
from connect.modules.directory.domain.details import GroupDetails
from connect.modules.directory.domain.entries import Person, Place
from connect.modules.directory.domain.groups import (
    PlaceGroup,
    PlaceLink,
    clean_group,
    clean_link,
    group_duplicate,
)
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow


@dataclass(frozen=True, slots=True)
class LinkedPlace:
    link: PlaceLink
    place: Place


@dataclass(frozen=True, slots=True)
class LinkedPerson:
    link: PlaceLink
    person: Person


class GroupService:
    def __init__(
        self,
        directory: DirectoryService,
        store: GroupStore,
        *,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._directory = directory
        self._store = store
        self._now = now

    # ---- groups ---------------------------------------------------------------------

    async def groups(self, tenant_id: UUID, *, include_inactive: bool = False) -> list[PlaceGroup]:
        return await self._store.groups(tenant_id, include_inactive=include_inactive)

    async def group(self, tenant_id: UUID, group_id: UUID) -> PlaceGroup:
        found = await self._store.get_group(tenant_id, group_id)
        if found is None:
            raise NotFoundError("that facility group is not in the directory")
        return found

    async def _named(self, group: PlaceGroup) -> PlaceGroup:
        cleaned = clean_group(group)
        group_duplicate(cleaned, await self._store.groups(cleaned.tenant_id, include_inactive=True))
        return cleaned

    async def add_group(
        self,
        tenant_id: UUID,
        by: UUID,
        name: str,
        notes: str = "",
        details: GroupDetails | None = None,
    ) -> PlaceGroup:
        now = self._now()
        group = await self._named(
            PlaceGroup(
                id=new_id(),
                tenant_id=tenant_id,
                name=name,
                notes=notes,
                details=details or GroupDetails(),
                created_at=now,
                updated_at=now,
                created_by=by,
                updated_by=by,
            )
        )
        await self._store.add_group(group)
        return group

    async def change_group(
        self,
        tenant_id: UUID,
        by: UUID,
        group_id: UUID,
        name: str,
        notes: str = "",
        details: GroupDetails | None = None,
    ) -> PlaceGroup:
        """Without `details` the group's saved code and contacts stay as they were."""
        before = await self.group(tenant_id, group_id)
        group = await self._named(
            replace(
                before,
                name=name,
                notes=notes,
                details=before.details if details is None else details,
                updated_at=self._now(),
                updated_by=by,
            )
        )
        await self._store.save_group(group)
        return group

    async def set_group_active(
        self, tenant_id: UUID, by: UUID, group_id: UUID, active: bool
    ) -> PlaceGroup:
        """A group is never deleted. An inactive one keeps its places and is not offered."""
        group = replace(
            await self.group(tenant_id, group_id),
            active=active,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_group(group)
        return group

    async def group_places(self, tenant_id: UUID, group_id: UUID) -> list[Place]:
        """The places in a group, by name, inactive ones too (marked so)."""
        await self.group(tenant_id, group_id)
        found = [
            place
            for place_id in await self._store.group_places(tenant_id, group_id)
            if (place := await self._directory.place(tenant_id, place_id)) is not None
        ]
        return sorted(found, key=lambda place: place.name.casefold())

    async def place_groups(self, tenant_id: UUID, place_id: UUID) -> list[PlaceGroup]:
        await self._directory.existing_place(tenant_id, place_id)
        ids = set(await self._store.place_groups(tenant_id, place_id))
        return [
            group
            for group in await self._store.groups(tenant_id, include_inactive=True)
            if group.id in ids
        ]

    async def add_to_group(self, tenant_id: UUID, group_id: UUID, place_id: UUID) -> None:
        """Put a place in a group. Both must be in use; a place already in it stays."""
        group = await self.group(tenant_id, group_id)
        place = await self._directory.existing_place(tenant_id, place_id)
        if not group.active:
            raise ValidationError(f"the group {group.name} is deactivated: reactivate it first")
        if not place.active:
            raise ValidationError(f"{place.name} is deactivated: reactivate it first")
        await self._store.add_to_group(tenant_id, group_id, place_id)

    async def remove_from_group(self, tenant_id: UUID, group_id: UUID, place_id: UUID) -> None:
        await self.group(tenant_id, group_id)
        if not await self._store.remove_from_group(tenant_id, group_id, place_id):
            raise NotFoundError("that place is not in the group")

    # ---- links ----------------------------------------------------------------------

    async def person_places(self, tenant_id: UUID, person_id: UUID) -> list[LinkedPlace]:
        """Where a doctor works: the main place first, then by name."""
        await self._directory.existing_person(tenant_id, person_id)
        found: list[LinkedPlace] = []
        for link in await self._store.links(tenant_id, person_id=person_id):
            place = await self._directory.place(tenant_id, link.place_id)
            if place is not None:
                found.append(LinkedPlace(link, place))
        return sorted(found, key=lambda item: (not item.link.main, item.place.name.casefold()))

    async def place_people(self, tenant_id: UUID, place_id: UUID) -> list[LinkedPerson]:
        """The doctors who work at a place, by last then first name."""
        await self._directory.existing_place(tenant_id, place_id)
        found: list[LinkedPerson] = []
        for link in await self._store.links(tenant_id, place_id=place_id):
            person = await self._directory.person(tenant_id, link.person_id)
            if person is not None:
                found.append(LinkedPerson(link, person))
        return sorted(
            found,
            key=lambda item: (item.person.last_name.casefold(), item.person.first_name.casefold()),
        )

    async def link(
        self,
        tenant_id: UUID,
        by: UUID,
        person_id: UUID,
        place_id: UUID,
        *,
        main: bool = False,
        note: str = "",
    ) -> PlaceLink:
        """Say a doctor works at a place, or change the link already there. Marking it the
        main place unmarks the doctor's other main place."""
        person = await self._directory.existing_person(tenant_id, person_id)
        place = await self._directory.existing_place(tenant_id, place_id)
        links = await self._store.links(tenant_id, person_id=person_id)
        before = next((link for link in links if link.place_id == place_id), None)
        if before is None and not person.active:
            raise ValidationError(f"{person.name} is deactivated: reactivate them first")
        if before is None and not place.active:
            raise ValidationError(f"{place.name} is deactivated: reactivate it first")
        link = clean_link(
            PlaceLink(
                tenant_id=tenant_id,
                person_id=person_id,
                place_id=place_id,
                created_at=before.created_at if before else self._now(),
                created_by=before.created_by if before else by,
                main=main,
                note=note,
            )
        )
        if main:
            for other in links:
                if other.main and other.place_id != place_id:
                    await self._store.save_link(replace(other, main=False))
        await self._store.save_link(link)
        return link

    async def unlink(self, tenant_id: UUID, person_id: UUID, place_id: UUID) -> None:
        if not await self._store.remove_link(tenant_id, person_id, place_id):
            raise NotFoundError("that doctor is not linked to that place")
