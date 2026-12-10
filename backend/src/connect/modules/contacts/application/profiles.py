"""The patient profile: the medical part of a contact who is a patient.

A separate service from `ContactService`, behind its own permissions, so a module or a
client that is not medical never reads or writes it. Reading the profile of a merged contact
gives the profile of the one kept.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from connect.modules.contacts.application.contacts import resolve
from connect.modules.contacts.application.ports import ContactStore, ListSource, ProfileStore
from connect.modules.contacts.domain.people import PatientProfile, clean_profile
from connect.platform.common.errors import NotFoundError
from connect.platform.common.time import utcnow


class PatientProfileService:
    def __init__(
        self,
        profiles: ProfileStore,
        contacts: ContactStore,
        lists: ListSource,
        *,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._profiles = profiles
        self._contacts = contacts
        self._lists = lists
        self._now = now

    async def get(self, tenant_id: UUID, contact_id: UUID) -> PatientProfile | None:
        """The profile, or None when the contact has none (or is not on file)."""
        person = await resolve(self._contacts, tenant_id, contact_id)
        if person is None:
            return None
        return await self._profiles.get(tenant_id, person.id)

    async def put(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, profile: PatientProfile
    ) -> PatientProfile:
        """Someone sets the medical part. What other modules keep in it stays as it was;
        the member id used to find the patient stays unless a new one is given."""
        person = await resolve(self._contacts, tenant_id, contact_id)
        if person is None:
            raise NotFoundError("that contact is not on file")
        before = await self._profiles.get(tenant_id, person.id)
        now = self._now()
        profile = clean_profile(
            replace(
                profile,
                contact_id=person.id,
                tenant_id=tenant_id,
                member_id=" ".join(profile.member_id.split())[:40]
                or (before.member_id if before else ""),
                held=before.held if before else {},
                updated_at=now,
                updated_by=by,
            ),
            await self._lists.current(tenant_id),
            dob=person.dob,
            today=now.date(),
        )
        await self._profiles.save(profile)
        return profile

    async def save(self, profile: PatientProfile) -> None:
        """A module saves the profile it read and changed by its own rules (Intake's patient
        record). The caller checked the fields."""
        await self._profiles.save(profile)

    async def with_member(self, tenant_id: UUID, member_id: str) -> list[UUID]:
        """The contacts whose profile carries this member id, a merged one given as the one
        kept, each once."""
        if not member_id.strip():
            return []
        found: dict[UUID, None] = {}
        for contact_id in await self._profiles.with_member(tenant_id, member_id):
            person = await resolve(self._contacts, tenant_id, contact_id)
            if person is not None:
                found[person.id] = None
        return list(found)
