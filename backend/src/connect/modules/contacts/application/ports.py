"""What the contacts use cases need from storage, from the lists of values, and from the
modules whose records point at a contact."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from connect.modules.contacts.domain.people import (
    ChannelConsent,
    Link,
    Merge,
    PatientProfile,
    Person,
    Search,
)
from connect.modules.reference.domain.lists import ListDef


@dataclass(frozen=True, slots=True)
class Scope:
    """What narrows a search besides names and the birth date."""

    ids: frozenset[UUID] | None = None
    """Only these contacts (found by a policy or an order number). None: any."""
    phone: str = ""
    """A phone of the contact, as 10 digits."""
    branch_id: UUID | None = None
    """Only the contacts of this branch."""
    branches: frozenset[UUID] | None = None
    """The branches the person searching may see; a contact with no branch is always
    seen. None: every branch."""


ANY = Scope()


class ContactStore(Protocol):
    """One client's contacts, their links and merges. Every call names the tenant."""

    async def get(self, tenant_id: UUID, contact_id: UUID) -> Person | None:
        """The record as stored, merged or not."""
        ...

    async def search(
        self,
        tenant_id: UUID,
        search: Search,
        *,
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
        scope: Scope = ANY,
    ) -> tuple[builtins.list[Person], int]:
        """One page, newest first, and how many fit in all. Merged records are never
        listed."""
        ...

    async def born_on(self, tenant_id: UUID, dates: Sequence[str]) -> builtins.list[Person]:
        """Active contacts, merged ones left out, born on one of these ISO dates."""
        ...

    async def index_phones(self, tenant_id: UUID, limit: int) -> int:
        """Write the phone fingerprints of up to `limit` contacts saved before they were
        kept. How many were done."""
        ...

    async def named(
        self, tenant_id: UUID, *, names: Sequence[str], dob: str, last_name_only: bool = False
    ) -> builtins.list[Person]:
        """Records, merged ones left out, born on `dob` with one of these names as first or
        last name (only as last name with `last_name_only`). At most 25."""
        ...

    async def add(self, person: Person) -> None: ...

    async def save(self, person: Person) -> None: ...

    async def consent(self, tenant_id: UUID, contact_id: UUID) -> ChannelConsent: ...

    async def save_consent(
        self, tenant_id: UUID, contact_id: UUID, consent: ChannelConsent
    ) -> None: ...

    async def links(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Link]:
        """Every link from or to the contact, oldest first."""
        ...

    async def get_link(self, tenant_id: UUID, link_id: UUID) -> Link | None: ...

    async def add_link(self, link: Link) -> None:
        """A second link of the same kind between the same two contacts is refused
        (`ConflictError`)."""
        ...

    async def save_link(self, link: Link) -> None: ...

    async def delete_link(self, tenant_id: UUID, link_id: UUID) -> None: ...

    async def move_links(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        """Every link of `from_id` now belongs to `to_id`. A link that would join `to_id`
        to itself, or repeat one it has, is dropped."""
        ...

    async def add_merge(self, merge: Merge, snapshot: Person) -> None:
        """Keep the merge with the merged record as it was, sealed."""
        ...

    async def merges(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Merge]:
        """Every merge into or of this contact, newest first."""
        ...


class ProfileStore(Protocol):
    """The patient profiles: the medical part of contacts who are patients."""

    async def get(self, tenant_id: UUID, contact_id: UUID) -> PatientProfile | None: ...

    async def save(self, profile: PatientProfile) -> None:
        """Add the profile or replace the one kept."""
        ...

    async def with_member(self, tenant_id: UUID, member_id: str) -> builtins.list[UUID]:
        """The contacts whose profile carries this member id."""
        ...

    async def with_legacy_ref(self, tenant_id: UUID, legacy_ref: str) -> builtins.list[UUID]:
        """The contacts whose profile carries this id of an earlier system."""
        ...

    async def move(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        """On a merge: the merged contact's profile becomes the kept one's, when the kept
        contact has none."""
        ...


class ListSource(Protocol):
    """The lists of values contacts checks fields against, with this client's own values.
    The host wires `reference` here."""

    async def current(self, tenant_id: UUID) -> tuple[ListDef, ...]: ...


class ContactMerged(Protocol):
    """A module whose records point at contacts, told in the same transaction when one
    contact is merged into another, so its records follow."""

    async def contact_merged(self, tenant_id: UUID, kept_id: UUID, merged_id: UUID) -> None: ...
