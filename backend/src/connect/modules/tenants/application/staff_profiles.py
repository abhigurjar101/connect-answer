"""People's work profiles: what an administrator keeps about each person beyond their role
(the old Add User and Edit User pages). Kept by email address, so a profile filled in with
an invitation is the person's profile once they accept."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.tenants.application.setup import Actor
from connect.modules.tenants.application.setup_ports import MemberStore
from connect.modules.tenants.domain.invitation import clean_invitation_email
from connect.modules.tenants.domain.staff_profile import StaffProfile, clean_staff_profile
from connect.platform.common.errors import NotFoundError
from connect.platform.common.time import utcnow
from connect.platform.tenancy.directory import PeopleDirectory


class StaffProfileStore(Protocol):
    async def get(self, tenant_id: UUID, email: str) -> StaffProfile | None: ...

    async def save(
        self, tenant_id: UUID, email: str, profile: StaffProfile, *, by: UUID, now: datetime
    ) -> None: ...


class StaffProfiles:
    def __init__(
        self,
        *,
        profiles: StaffProfileStore,
        members: MemberStore,
        directory: PeopleDirectory,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._profiles = profiles
        self._members = members
        self._directory = directory
        self._clock = clock or utcnow

    async def _email_of(self, tenant_id: UUID, user_id: UUID) -> str:
        if await self._members.get(tenant_id, user_id) is None:
            raise NotFoundError("this person is not in the organization")
        person = (await self._directory.describe([user_id])).get(user_id)
        if person is None or not person.email:
            raise NotFoundError("this person is not in the organization")
        return person.email.strip().lower()

    async def of_member(self, actor: Actor, tenant_id: UUID, user_id: UUID) -> StaffProfile:
        actor.require_administrator()
        email = await self._email_of(tenant_id, user_id)
        return await self._profiles.get(tenant_id, email) or StaffProfile()

    async def save_for_member(
        self, actor: Actor, tenant_id: UUID, user_id: UUID, profile: StaffProfile
    ) -> StaffProfile:
        actor.require_administrator()
        email = await self._email_of(tenant_id, user_id)
        return await self._save(actor, tenant_id, email, profile)

    async def save_for_email(
        self, actor: Actor, tenant_id: UUID, email: str, profile: StaffProfile
    ) -> StaffProfile:
        """For a person just invited: kept until they accept with this address."""
        actor.require_administrator()
        return await self._save(actor, tenant_id, clean_invitation_email(email), profile)

    async def _save(
        self, actor: Actor, tenant_id: UUID, email: str, profile: StaffProfile
    ) -> StaffProfile:
        cleaned = clean_staff_profile(profile)
        await self._profiles.save(tenant_id, email, cleaned, by=actor.user_id, now=self._clock())
        return cleaned
