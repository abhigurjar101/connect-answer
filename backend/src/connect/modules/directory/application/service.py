"""The directory's use cases: finding, adding, changing, deactivating and reactivating an
outside person or place.

Who may do it is decided before the call: by the route's permission for the directory's
own routes, and by the calling module (Intake checks for an administrator on its old
routes). An entry is never deleted: deactivating keeps it on the records that point at
it. Other modules keep the ids of the entries they use; no database key joins them.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from connect.modules.directory.application.ports import DirectoryStore, ListSource, Members
from connect.modules.directory.domain.entries import (
    Person,
    Place,
    clean_person,
    clean_place,
    person_duplicate,
    place_duplicate,
)
from connect.modules.reference.domain.lists import ListDef
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

MAX_PAGE = 200


class DirectoryService:
    def __init__(
        self,
        store: DirectoryStore,
        lists: ListSource,
        *,
        now: Callable[[], datetime] = utcnow,
        members: Members | None = None,
    ) -> None:
        self._store = store
        self._lists = lists
        self._now = now
        self._members = members

    async def lists(self, tenant_id: UUID) -> tuple[ListDef, ...]:
        """The lists the directory checks fields against, with this client's own values."""
        return await self._lists.current(tenant_id)

    async def _rep(self, tenant_id: UUID, rep_user_id: UUID | None) -> None:
        """A marketing rep is one of the organization's people."""
        if rep_user_id is None:
            return
        if self._members is None or not await self._members.is_member(tenant_id, rep_user_id):
            raise ValidationError("choose the rep from your organization's people")

    # ---- people ---------------------------------------------------------------------

    async def people(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Person], int]:
        """One page of the people. Inactive people only when asked for, so a person
        choosing one is not offered one."""
        return await self._store.people(
            tenant_id,
            query=query,
            include_inactive=include_inactive,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def person(self, tenant_id: UUID, person_id: UUID) -> Person | None:
        return await self._store.get_person(tenant_id, person_id)

    async def people_like(self, tenant_id: UUID, *, npi: str, phone: str, fax: str) -> list[Person]:
        return await self._store.people_like(tenant_id, npi=npi, phone=phone, fax=fax)

    async def existing_person(self, tenant_id: UUID, person_id: UUID) -> Person:
        person = await self._store.get_person(tenant_id, person_id)
        if person is None:
            raise NotFoundError("that doctor is not in the directory")
        return person

    async def _checked_person(self, tenant_id: UUID, person: Person) -> Person:
        cleaned = clean_person(person, await self._lists.current(tenant_id))
        others = await self._store.people_like(
            tenant_id, npi=cleaned.npi, phone="", fax=cleaned.fax
        )
        person_duplicate(cleaned, others)
        return cleaned

    async def add_person(
        self, tenant_id: UUID, by: UUID, person: Person, *, legacy_id: str | None = None
    ) -> Person:
        """Someone adds a person. The same NPI twice, or the same name and fax without an
        NPI, is refused with the entry already there. With a `legacy_id` the person was
        loaded by the data loader: its source says so."""
        now = self._now()
        person = await self._checked_person(
            tenant_id,
            replace(
                person,
                id=new_id(),
                tenant_id=tenant_id,
                created_at=now,
                updated_at=now,
                created_by=by,
                updated_by=by,
                source="legacy" if legacy_id else "person",
                active=True,
                legacy_id=legacy_id or None,
                pecos_enrolled=None,
                pecos_checked_at=None,
            ),
        )
        await self._rep(tenant_id, person.rep_user_id)
        await self._rep(tenant_id, person.details.secondary_rep_user_id)
        await self._store.add_person(person)
        return person

    async def change_person(
        self,
        tenant_id: UUID,
        by: UUID,
        person_id: UUID,
        person: Person,
        *,
        keep_details: bool = False,
    ) -> Person:
        """Someone changes a person. Who added it, and when, stay as they were, and so does
        the last PECOS answer unless the NPI changed. A rep is checked only when changed,
        so a rep who left does not stop the rest being saved."""
        before = await self.existing_person(tenant_id, person_id)
        if keep_details:
            person = replace(person, details=before.details)
        person = await self._checked_person(
            tenant_id,
            replace(
                person,
                id=before.id,
                tenant_id=tenant_id,
                created_at=before.created_at,
                created_by=before.created_by,
                source=before.source,
                active=before.active,
                legacy_id=before.legacy_id,
                updated_at=self._now(),
                updated_by=by,
            ),
        )
        same_npi = person.npi == before.npi
        person = replace(
            person,
            pecos_enrolled=before.pecos_enrolled if same_npi else None,
            pecos_checked_at=before.pecos_checked_at if same_npi else None,
        )
        if person.rep_user_id != before.rep_user_id:
            await self._rep(tenant_id, person.rep_user_id)
        second = person.details.secondary_rep_user_id
        if second != before.details.secondary_rep_user_id:
            await self._rep(tenant_id, second)
        await self._store.save_person(person)
        return person

    async def record_pecos(
        self, tenant_id: UUID, person_id: UUID, enrolled: bool, at: datetime
    ) -> Person:
        """Keep what CMS's Order and Referring data said about the person's NPI."""
        person = replace(
            await self.existing_person(tenant_id, person_id),
            pecos_enrolled=enrolled,
            pecos_checked_at=at,
        )
        await self._store.save_person(person)
        return person

    async def set_person_active(
        self, tenant_id: UUID, by: UUID, person_id: UUID, active: bool
    ) -> Person:
        """A person is never deleted: deactivating keeps it on the records it is on."""
        person = replace(
            await self.existing_person(tenant_id, person_id),
            active=active,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_person(person)
        return person

    async def record_person(self, person: Person) -> None:
        """An AI employee adds a person it found on a document. The caller has already
        found no entry for it and checked the NPI and the name."""
        await self._store.add_person(person)

    async def update_numbers(
        self, tenant_id: UUID, by: UUID, person_id: UUID, *, phone: str, fax: str
    ) -> Person:
        """A person confirmed the phone and fax numbers a document gave. An empty number
        keeps the one in the directory."""
        person = await self.existing_person(tenant_id, person_id)
        person = replace(
            person,
            fax=fax or person.fax,
            phone=phone or person.phone,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_person(person)
        return person

    # ---- places ---------------------------------------------------------------------

    async def places(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Place], int]:
        return await self._store.places(
            tenant_id,
            query=query,
            include_inactive=include_inactive,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def place(self, tenant_id: UUID, place_id: UUID) -> Place | None:
        return await self._store.get_place(tenant_id, place_id)

    async def places_like(self, tenant_id: UUID, *, npi: str, name: str, fax: str) -> list[Place]:
        return await self._store.places_like(tenant_id, npi=npi, name=name, fax=fax)

    async def existing_place(self, tenant_id: UUID, place_id: UUID) -> Place:
        place = await self._store.get_place(tenant_id, place_id)
        if place is None:
            raise NotFoundError("that facility is not in the directory")
        return place

    async def _checked_place(self, tenant_id: UUID, place: Place) -> Place:
        cleaned = clean_place(place, await self._lists.current(tenant_id))
        others = await self._store.places_like(
            tenant_id, npi=cleaned.npi, name=cleaned.name, fax=cleaned.fax
        )
        place_duplicate(cleaned, others)
        return cleaned

    async def add_place(
        self, tenant_id: UUID, by: UUID, place: Place, *, legacy_id: str | None = None
    ) -> Place:
        now = self._now()
        place = await self._checked_place(
            tenant_id,
            replace(
                place,
                id=new_id(),
                tenant_id=tenant_id,
                created_at=now,
                updated_at=now,
                created_by=by,
                updated_by=by,
                source="legacy" if legacy_id else "person",
                active=True,
                legacy_id=legacy_id or None,
            ),
        )
        await self._rep(tenant_id, place.rep_user_id)
        await self._rep(tenant_id, place.details.secondary_rep_user_id)
        await self._store.add_place(place)
        return place

    async def change_place(
        self,
        tenant_id: UUID,
        by: UUID,
        place_id: UUID,
        place: Place,
        *,
        keep_details: bool = False,
    ) -> Place:
        """With `keep_details` the saved details stay as they were (a caller that does not
        send them)."""
        before = await self.existing_place(tenant_id, place_id)
        if keep_details:
            place = replace(place, details=before.details)
        place = await self._checked_place(
            tenant_id,
            replace(
                place,
                id=before.id,
                tenant_id=tenant_id,
                created_at=before.created_at,
                created_by=before.created_by,
                source=before.source,
                active=before.active,
                legacy_id=before.legacy_id,
                updated_at=self._now(),
                updated_by=by,
            ),
        )
        if place.rep_user_id != before.rep_user_id:
            await self._rep(tenant_id, place.rep_user_id)
        second = place.details.secondary_rep_user_id
        if second != before.details.secondary_rep_user_id:
            await self._rep(tenant_id, second)
        await self._store.save_place(place)
        return place

    async def set_place_active(
        self, tenant_id: UUID, by: UUID, place_id: UUID, active: bool
    ) -> Place:
        place = replace(
            await self.existing_place(tenant_id, place_id),
            active=active,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_place(place)
        return place

    async def record_place(self, place: Place) -> None:
        """An AI employee adds a place it found on a document."""
        await self._store.add_place(place)
