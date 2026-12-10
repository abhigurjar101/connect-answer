"""The contact use cases: finding, adding with a duplicate check, changing, deactivating and
reactivating a contact, its consent, its links to other contacts, and merging two records
of one person.

Who may do it is decided before the call: by the route's permission for the contacts
routes, and by the calling module on its own routes. A contact is never deleted. A merged
contact stays, inactive, pointing at the one kept; reading it gives the one kept. Other
modules keep a contact's id on their records, with no database key between the modules;
a module told of merges (`ContactMerged`) moves its own records in the same transaction.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.contacts.application.ports import (
    ContactMerged,
    ContactStore,
    ListSource,
    ProfileStore,
    Scope,
)
from connect.modules.contacts.application.record_ports import RecordPorts
from connect.modules.contacts.domain.people import (
    ChannelConsent,
    Link,
    Merge,
    Person,
    call_consent,
    check_merge,
    clean_link,
    clean_person,
    duplicates,
    merged_person,
    phone_digits,
    search_terms,
)
from connect.modules.contacts.domain.record import (
    FIELD_LABEL,
    PERSON_FIELDS,
    ChangeEntry,
    ChangePart,
    field_changes,
    identity_changes,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

MAX_PAGE = 200
MAX_HOPS = 20
"""How many merges one after another a read follows."""


@dataclass(frozen=True, slots=True)
class Added:
    """What adding a contact did: the contact added, or the records it may be a second of
    and nothing added."""

    contact: Person | None
    duplicates: tuple[Person, ...] = ()


async def resolve(store: ContactStore, tenant_id: UUID, contact_id: UUID) -> Person | None:
    """The contact, or the one it was merged into."""
    person = await store.get(tenant_id, contact_id)
    hops = 0
    while person is not None and person.merged_into is not None and hops < MAX_HOPS:
        person = await store.get(tenant_id, person.merged_into)
        hops += 1
    return person


class ContactWatcher(Protocol):
    """Told when someone adds (`created`) or changes a contact, after it is kept."""

    async def contact_changed(self, person: Person, *, created: bool) -> None: ...


class ContactService:
    def __init__(
        self,
        store: ContactStore,
        lists: ListSource,
        *,
        profiles: ProfileStore | None = None,
        followers: Sequence[ContactMerged] = (),
        now: Callable[[], datetime] = utcnow,
        ports: RecordPorts | None = None,
        watchers: Sequence[ContactWatcher] = (),
    ) -> None:
        self._store = store
        self._lists = lists
        self._profiles = profiles
        self._followers = tuple(followers)
        # Told when someone adds or changes a contact, in the same transaction
        # (integrations' HL7 feed).
        self._watchers = tuple(watchers)
        self._now = now
        self._ports = ports or RecordPorts()

    # ---- finding ----------------------------------------------------------------------

    async def search(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
        phone: str = "",
        member_id: str = "",
        order_number: str = "",
        branch_id: UUID | None = None,
        user_id: UUID | None = None,
        legacy_ref: str = "",
        order_external_id: str = "",
        tracking: str = "",
    ) -> tuple[list[Person], int]:
        """One page, newest first. A date in the search is a date of birth; each other word
        must be the person's first or last name, as written. A phone, a policy's member id
        and an order's number narrow it further; with `user_id` only the contacts of the
        branches that person may see are listed (all, when none are set for them)."""
        ids: set[UUID] | None = None
        if member_id.strip():
            found = set(await self._member_contacts(tenant_id, member_id))
            ids = found
        if order_number.strip():
            numbers = self._ports.order_numbers
            owner = await numbers.contact_of(tenant_id, order_number) if numbers else None
            owner = (await self._resolved(tenant_id, owner)) if owner else None
            mine = {owner} if owner else set[UUID]()
            ids = mine if ids is None else ids & mine
        if legacy_ref.strip():
            profiles = self._profiles
            raw = await profiles.with_legacy_ref(tenant_id, legacy_ref) if profiles else []
            mine = await self._kept(tenant_id, raw)
            ids = mine if ids is None else ids & mine
        numbers = self._ports.order_numbers
        if order_external_id.strip():
            external = order_external_id
            raw = await numbers.contacts_of_external(tenant_id, external) if numbers else []
            mine = await self._kept(tenant_id, raw)
            ids = mine if ids is None else ids & mine
        if tracking.strip():
            raw = await numbers.contacts_of_tracking(tenant_id, tracking) if numbers else []
            mine = await self._kept(tenant_id, raw)
            ids = mine if ids is None else ids & mine
        digits = ""
        if phone.strip():
            digits = phone_digits(phone)
            if not digits:
                raise ValidationError("search a phone by its 10 digits")
            await self._store.index_phones(tenant_id, 5000)
        branches = None
        if user_id is not None and self._ports.store is not None:
            allowed = await self._ports.store.branch_access(tenant_id, user_id)
            branches = allowed or None
        return await self._store.search(
            tenant_id,
            search_terms(query),
            include_inactive=include_inactive,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
            scope=Scope(
                ids=frozenset(ids) if ids is not None else None,
                phone=digits,
                branch_id=branch_id,
                branches=branches,
            ),
        )

    async def _kept(self, tenant_id: UUID, raw: list[UUID]) -> set[UUID]:
        found: set[UUID] = set()
        for contact_id in raw:
            kept = await self._resolved(tenant_id, contact_id)
            if kept is not None:
                found.add(kept)
        return found

    async def _resolved(self, tenant_id: UUID, contact_id: UUID) -> UUID | None:
        person = await resolve(self._store, tenant_id, contact_id)
        return person.id if person is not None else None

    async def _member_contacts(self, tenant_id: UUID, member_id: str) -> set[UUID]:
        found: set[UUID] = set()
        raw: list[UUID] = []
        if self._ports.policies is not None:
            raw += await self._ports.policies.with_member(tenant_id, member_id)
        if self._profiles is not None:
            raw += await self._profiles.with_member(tenant_id, member_id)
        for contact_id in raw:
            kept = await self._resolved(tenant_id, contact_id)
            if kept is not None:
                found.add(kept)
        return found

    async def get(self, tenant_id: UUID, contact_id: UUID) -> Person | None:
        """The contact, or the one it was merged into."""
        return await resolve(self._store, tenant_id, contact_id)

    async def existing(self, tenant_id: UUID, contact_id: UUID) -> Person:
        person = await self.get(tenant_id, contact_id)
        if person is None:
            raise NotFoundError("that contact is not on file")
        return person

    async def candidates(self, tenant_id: UUID, *, names: Sequence[str], dob: str) -> list[Person]:
        """Contacts born on `dob` with one of these names as first or last name: who an AI
        employee's matcher chooses from. Merged records are left out."""
        if not dob or not any(name.strip() for name in names):
            return []
        return await self._store.named(tenant_id, names=names, dob=dob)

    # ---- adding and changing ----------------------------------------------------------

    async def add(
        self,
        tenant_id: UUID,
        by: UUID,
        person: Person,
        *,
        allow_duplicate: bool = False,
        legacy_id: str | None = None,
    ) -> Added:
        """Someone adds a contact. The same last name and date of birth, with the same first
        name or a phone in common, may be a second record of someone on file: those are
        given back and nothing is added, unless the person says to add it anyway."""
        now = self._now()
        person = clean_person(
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
                merged_into=None,
            ),
            await self._lists.current(tenant_id),
            now.date(),
        )
        await self._check_branch(tenant_id, person.branch_id)
        if not allow_duplicate and person.dob:
            others = await self._store.named(
                tenant_id, names=[person.last_name], dob=person.dob, last_name_only=True
            )
            found = duplicates(person, others)
            if found:
                return Added(None, found)
        await self._store.add(person)
        for watcher in self._watchers:
            await watcher.contact_changed(person, created=True)
        return Added(person)

    async def _check_branch(self, tenant_id: UUID, branch_id: UUID | None) -> None:
        if branch_id is None:
            return
        branches = self._ports.branches
        if branches is None or branch_id not in await branches.names(tenant_id):
            raise ValidationError("that branch is not one of your branches")

    async def identity_locked(self, tenant_id: UUID, contact_id: UUID) -> bool:
        """Whether the fields that say who the person is are locked: the setting is on and
        a device is registered to them (a serial number delivered on one of their
        orders)."""
        store, equipment = self._ports.store, self._ports.equipment
        if store is None or equipment is None:
            return False
        if not (await store.settings(tenant_id)).lock_identity:
            return False
        lines = await equipment.on_file(tenant_id, contact_id)
        return any(line.serial and line.with_person for line in lines)

    async def journal(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        part: ChangePart,
        before: Mapping[str, object],
        after: Mapping[str, object],
        names: Sequence[str],
        *,
        by: UUID | None,
        what: str = "",
    ) -> None:
        """Keep who changed which fields and when, when any did."""
        store = self._ports.store
        if store is None:
            return
        changes = field_changes(before, after, names)
        if not changes:
            return
        await store.add_change(
            ChangeEntry(
                id=new_id(),
                tenant_id=tenant_id,
                contact_id=contact_id,
                part=part,
                at=self._now(),
                by=by,
                changes=changes,
                what=what,
            )
        )

    async def change(
        self,
        tenant_id: UUID,
        by: UUID,
        contact_id: UUID,
        person: Person,
        *,
        override_lock: bool = False,
    ) -> Person:
        """Someone changes a contact. Who added it and when, where it came from, its status
        and whether it is active stay as they were. Once a device is registered to the
        person their names and birth date are locked, unless the person changing them may
        unlock them (`override_lock`)."""
        before = await self.existing(tenant_id, contact_id)
        now = self._now()
        person = clean_person(
            replace(
                person,
                id=before.id,
                tenant_id=tenant_id,
                created_at=before.created_at,
                created_by=before.created_by,
                source=before.source,
                legacy_id=before.legacy_id,
                merged_into=None,
                active=before.active,
                status=before.status,
                updated_at=now,
                updated_by=by,
            ),
            await self._lists.current(tenant_id),
            now.date(),
        )
        if person.branch_id != before.branch_id:
            await self._check_branch(tenant_id, person.branch_id)
        locked = identity_changes(before, person)
        if locked and not override_lock and await self.identity_locked(tenant_id, before.id):
            named = ", ".join(FIELD_LABEL[name].lower() for name in locked)
            raise ConflictError(
                f"a device is registered to this person, so their {named} cannot be changed"
                " here; ask someone allowed to unlock identity fields"
            )
        await self._store.save(person)
        await self.journal(
            tenant_id, person.id, "contact", asdict(before), asdict(person), PERSON_FIELDS, by=by
        )
        for watcher in self._watchers:
            await watcher.contact_changed(person, created=False)
        return person

    async def set_active(self, tenant_id: UUID, by: UUID, contact_id: UUID, active: bool) -> Person:
        """Make a contact inactive or active again. A person with open orders stays active:
        complete or cancel the orders first."""
        before = await self.existing(tenant_id, contact_id)
        if not active and before.active and self._ports.open_orders is not None:
            count = await self._ports.open_orders.open_orders(tenant_id, before.id)
            if count:
                orders = "an open order" if count == 1 else f"{count} open orders"
                raise ConflictError(
                    f"this person has {orders}; complete or cancel them before making the"
                    " person inactive"
                )
        person = replace(before, active=active, updated_at=self._now(), updated_by=by)
        await self._store.save(person)
        await self.journal(
            tenant_id,
            person.id,
            "contact",
            {"active": before.active},
            {"active": active},
            ("active",),
            by=by,
        )
        return person

    async def record(self, person: Person) -> None:
        """An AI employee adds a contact it found on a document. The caller has already
        matched it against the contacts on file and checked its fields."""
        await self._store.add(person)

    async def update(self, person: Person) -> None:
        """A module saves a contact it read and changed by its own rules (Intake's patient
        record). The caller checked the fields."""
        await self._store.save(person)

    # ---- consent ----------------------------------------------------------------------

    async def consent(self, tenant_id: UUID, contact_id: UUID) -> ChannelConsent:
        person = await self.get(tenant_id, contact_id)
        if person is None:
            return ChannelConsent()
        return await self._store.consent(tenant_id, person.id)

    async def save_consent(
        self, tenant_id: UUID, contact_id: UUID, consent: ChannelConsent
    ) -> None:
        person = await self.existing(tenant_id, contact_id)
        await self._store.save_consent(tenant_id, person.id, consent)

    async def record_call_consent(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        *,
        call: bool,
        written: bool,
        source: str,
        wording_version: str,
        by: UUID,
    ) -> ChannelConsent:
        """A person records the contact's consent to calls, and whether a written permission
        is on file (Medicare's supplier call rule). Text and email consent stay as they
        are."""
        person = await self.existing(tenant_id, contact_id)
        before = await self._store.consent(tenant_id, person.id)
        after = call_consent(
            before,
            call=call,
            written=written,
            source=source,
            wording_version=wording_version,
            by=by,
            at=self._now(),
        )
        await self._store.save_consent(tenant_id, person.id, after)
        await self.journal(
            tenant_id,
            person.id,
            "consent",
            {"call": before.call, "call_written": before.call_written},
            {"call": after.call, "call_written": after.call_written},
            ("call", "call_written"),
            by=by,
        )
        return after

    # ---- links ------------------------------------------------------------------------

    async def links(self, tenant_id: UUID, contact_id: UUID) -> list[Link]:
        person = await self.existing(tenant_id, contact_id)
        return await self._store.links(tenant_id, person.id)

    async def _own_link(self, tenant_id: UUID, contact_id: UUID, link_id: UUID) -> Link:
        person = await self.existing(tenant_id, contact_id)
        link = await self._store.get_link(tenant_id, link_id)
        if link is None or person.id not in (link.contact_id, link.linked_contact_id):
            raise NotFoundError("that link is not on this contact")
        return link

    async def add_link(
        self,
        tenant_id: UUID,
        by: UUID,
        contact_id: UUID,
        linked_contact_id: UUID,
        kind: str,
        notes: str = "",
        *,
        legacy_id: str | None = None,
        relationship: str = "",
    ) -> Link:
        """Link another contact to this one as its responsible party, emergency contact,
        guardian or other. A contact is never linked to itself, and the same kind of link
        between the same two contacts is kept once."""
        person = await self.existing(tenant_id, contact_id)
        linked = await self.existing(tenant_id, linked_contact_id)
        link = clean_link(
            Link(
                id=new_id(),
                tenant_id=tenant_id,
                contact_id=person.id,
                linked_contact_id=linked.id,
                kind=kind,
                created_at=self._now(),
                notes=notes,
                relationship=relationship,
                created_by=by,
                source="legacy" if legacy_id else "person",
                legacy_id=legacy_id or None,
            ),
            await self._lists.current(tenant_id),
        )
        await self._store.add_link(link)
        return link

    async def change_link(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        link_id: UUID,
        kind: str,
        notes: str = "",
        relationship: str | None = None,
    ) -> Link:
        """`relationship` None keeps the one on file."""
        before = await self._own_link(tenant_id, contact_id, link_id)
        link = clean_link(
            replace(
                before,
                kind=kind,
                notes=notes,
                relationship=before.relationship if relationship is None else relationship,
            ),
            await self._lists.current(tenant_id),
        )
        await self._store.save_link(link)
        return link

    async def remove_link(self, tenant_id: UUID, contact_id: UUID, link_id: UUID) -> None:
        link = await self._own_link(tenant_id, contact_id, link_id)
        await self._store.delete_link(tenant_id, link.id)

    # ---- merging ----------------------------------------------------------------------

    async def merge(self, tenant_id: UUID, by: UUID, kept_id: UUID, merged_id: UUID) -> Person:
        """Make `merged_id` part of `kept_id`. Its links move to the one kept, and so does
        its patient profile when the one kept has none. It stays on file, inactive, pointing
        at the one kept, with a sealed copy of it as it was in the history. Every module
        told of merges moves its own records in the same transaction."""
        kept = await self._store.get(tenant_id, kept_id)
        merged = await self._store.get(tenant_id, merged_id)
        if kept is None or merged is None:
            raise NotFoundError("that contact is not on file")
        check_merge(kept, merged)
        now = self._now()
        await self._store.save(merged_person(merged, kept.id, by=by, at=now))
        await self._store.move_links(tenant_id, merged.id, kept.id)
        if self._profiles is not None:
            await self._profiles.move(tenant_id, merged.id, kept.id)
        if self._ports.store is not None:
            await self._ports.store.move(tenant_id, merged.id, kept.id)
        await self._store.add_merge(
            Merge(
                id=new_id(),
                tenant_id=tenant_id,
                kept_id=kept.id,
                merged_id=merged.id,
                merged_by=by,
                merged_at=now,
            ),
            merged,
        )
        for follower in self._followers:
            await follower.contact_merged(tenant_id, kept.id, merged.id)
        return kept

    async def merges(self, tenant_id: UUID, contact_id: UUID) -> list[Merge]:
        """Every merge into this contact or of it, newest first."""
        person = await self._store.get(tenant_id, contact_id)
        if person is None:
            raise NotFoundError("that contact is not on file")
        return await self._store.merges(tenant_id, contact_id)
