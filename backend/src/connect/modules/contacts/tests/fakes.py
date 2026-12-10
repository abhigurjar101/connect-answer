"""In-memory storage for contacts tests, and for any module's tests that need contacts
(Intake's tests use it). Values are kept as they are; the real store seals them."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from connect.modules.contacts.application.ports import ANY, Scope
from connect.modules.contacts.domain.people import (
    ChannelConsent,
    Link,
    Merge,
    PatientProfile,
    Person,
    Search,
    identifier_key,
    person_matches,
    words,
)
from connect.modules.contacts.domain.record import (
    ChangeEntry,
    ClinicalEntry,
    ContactAlert,
    ContactSettings,
)
from connect.modules.reference.domain.lists import ListDef
from connect.platform.common.errors import ConflictError


class FixedLists:
    def __init__(self, lists: Sequence[ListDef]) -> None:
        self._lists = tuple(lists)

    async def current(self, tenant_id: UUID) -> tuple[ListDef, ...]:
        return self._lists


def in_scope(person: Person, scope: Scope) -> bool:
    if scope.ids is not None and person.id not in scope.ids:
        return False
    if scope.phone and scope.phone not in person.phones:
        return False
    if scope.branch_id is not None and person.branch_id != scope.branch_id:
        return False
    return not (
        scope.branches is not None
        and person.branch_id is not None
        and person.branch_id not in scope.branches
    )


class MemoryContactStore:
    def __init__(self) -> None:
        self.rows: dict[UUID, Person] = {}
        self.consents: dict[UUID, ChannelConsent] = {}
        self.link_rows: dict[UUID, Link] = {}
        self.merge_rows: list[tuple[Merge, Person]] = []

    async def get(self, tenant_id: UUID, contact_id: UUID) -> Person | None:
        person = self.rows.get(contact_id)
        return person if person is not None and person.tenant_id == tenant_id else None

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
        found = sorted(
            (
                person
                for person in self.rows.values()
                if person.tenant_id == tenant_id
                and person.merged_into is None
                and (include_inactive or person.active)
                and person_matches(person, search)
                and in_scope(person, scope)
            ),
            key=lambda person: (person.created_at, person.id),
            reverse=True,
        )
        return found[offset : offset + limit], len(found)

    async def born_on(self, tenant_id: UUID, dates: Sequence[str]) -> builtins.list[Person]:
        wanted = set(dates)
        return [
            person
            for person in self.rows.values()
            if person.tenant_id == tenant_id
            and person.merged_into is None
            and person.active
            and person.dob in wanted
        ]

    async def index_phones(self, tenant_id: UUID, limit: int) -> int:
        return 0

    async def named(
        self, tenant_id: UUID, *, names: Sequence[str], dob: str, last_name_only: bool = False
    ) -> builtins.list[Person]:
        wanted = {words(name) for name in names} - {""}
        found: list[Person] = []
        for person in self.rows.values():
            if person.tenant_id != tenant_id or person.merged_into is not None:
                continue
            if not dob or person.dob != dob:
                continue
            own = {words(person.last_name)}
            if not last_name_only:
                own.add(words(person.first_name))
            if own & wanted:
                found.append(person)
        return found[:25]

    async def add(self, person: Person) -> None:
        assert person.id not in self.rows, "the database refuses a second row with this id"
        self.rows[person.id] = person

    async def save(self, person: Person) -> None:
        if person.id in self.rows:
            self.rows[person.id] = person

    async def consent(self, tenant_id: UUID, contact_id: UUID) -> ChannelConsent:
        return self.consents.get(contact_id, ChannelConsent())

    async def save_consent(
        self, tenant_id: UUID, contact_id: UUID, consent: ChannelConsent
    ) -> None:
        self.consents[contact_id] = consent

    async def links(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Link]:
        return sorted(
            (
                link
                for link in self.link_rows.values()
                if link.tenant_id == tenant_id
                and contact_id in (link.contact_id, link.linked_contact_id)
            ),
            key=lambda link: (link.created_at, link.id),
        )

    async def get_link(self, tenant_id: UUID, link_id: UUID) -> Link | None:
        link = self.link_rows.get(link_id)
        return link if link is not None and link.tenant_id == tenant_id else None

    def _same(self, link: Link) -> bool:
        return any(
            other.id != link.id
            and (other.contact_id, other.linked_contact_id, other.kind)
            == (link.contact_id, link.linked_contact_id, link.kind)
            for other in self.link_rows.values()
        )

    async def add_link(self, link: Link) -> None:
        if self._same(link):
            raise ConflictError("these two contacts are already linked that way")
        self.link_rows[link.id] = link

    async def save_link(self, link: Link) -> None:
        if self._same(link):
            raise ConflictError("these two contacts are already linked that way")
        self.link_rows[link.id] = link

    async def delete_link(self, tenant_id: UUID, link_id: UUID) -> None:
        self.link_rows.pop(link_id, None)

    async def move_links(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        for link in await self.links(tenant_id, from_id):
            moved = replace(
                link,
                contact_id=to_id if link.contact_id == from_id else link.contact_id,
                linked_contact_id=to_id
                if link.linked_contact_id == from_id
                else link.linked_contact_id,
            )
            if moved.contact_id == moved.linked_contact_id or self._same(moved):
                del self.link_rows[link.id]
            else:
                self.link_rows[link.id] = moved

    async def add_merge(self, merge: Merge, snapshot: Person) -> None:
        self.merge_rows.append((merge, snapshot))

    async def merges(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Merge]:
        return sorted(
            (
                merge
                for merge, _snapshot in self.merge_rows
                if merge.tenant_id == tenant_id and contact_id in (merge.kept_id, merge.merged_id)
            ),
            key=lambda merge: merge.merged_at,
            reverse=True,
        )


class MemoryProfileStore:
    def __init__(self) -> None:
        self.rows: dict[UUID, PatientProfile] = {}

    async def get(self, tenant_id: UUID, contact_id: UUID) -> PatientProfile | None:
        profile = self.rows.get(contact_id)
        return profile if profile is not None and profile.tenant_id == tenant_id else None

    async def save(self, profile: PatientProfile) -> None:
        self.rows[profile.contact_id] = profile

    async def with_member(self, tenant_id: UUID, member_id: str) -> builtins.list[UUID]:
        member = identifier_key(member_id)
        return [
            profile.contact_id
            for profile in self.rows.values()
            if member
            and profile.tenant_id == tenant_id
            and identifier_key(profile.member_id) == member
        ]

    async def with_legacy_ref(self, tenant_id: UUID, legacy_ref: str) -> builtins.list[UUID]:
        wanted = identifier_key(legacy_ref)
        return [
            profile.contact_id
            for profile in self.rows.values()
            if wanted
            and profile.tenant_id == tenant_id
            and identifier_key(profile.extra.legacy_ref) == wanted
        ]

    async def move(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        if to_id in self.rows or from_id not in self.rows:
            return
        self.rows[to_id] = replace(self.rows.pop(from_id), contact_id=to_id)


class MemoryRecordStore:
    """Contacts' own tables around a contact, in memory."""

    def __init__(self) -> None:
        self.alert_rows: dict[UUID, ContactAlert] = {}
        self.clinical_rows: dict[UUID, ClinicalEntry] = {}
        self.recent_rows: dict[tuple[UUID, UUID], datetime] = {}
        self.access: dict[UUID, frozenset[UUID]] = {}
        self.saved_settings: dict[UUID, ContactSettings] = {}
        self.change_rows: list[ChangeEntry] = []
        self.greetings: dict[tuple[UUID, int], UUID | None] = {}

    async def alerts(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[ContactAlert]:
        return [a for a in self.alert_rows.values() if a.contact_id == contact_id]

    async def get_alert(self, tenant_id: UUID, alert_id: UUID) -> ContactAlert | None:
        return self.alert_rows.get(alert_id)

    async def save_alert(self, alert: ContactAlert) -> None:
        self.alert_rows[alert.id] = alert

    async def clinical(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[ClinicalEntry]:
        return [e for e in self.clinical_rows.values() if e.contact_id == contact_id]

    async def get_clinical(self, tenant_id: UUID, entry_id: UUID) -> ClinicalEntry | None:
        return self.clinical_rows.get(entry_id)

    async def save_clinical(self, entry: ClinicalEntry) -> None:
        self.clinical_rows[entry.id] = entry

    async def opened(self, tenant_id: UUID, user_id: UUID, contact_id: UUID, at: datetime) -> None:
        self.recent_rows[(user_id, contact_id)] = at

    async def recent(self, tenant_id: UUID, user_id: UUID, limit: int) -> builtins.list[UUID]:
        mine = [(at, c) for (u, c), at in self.recent_rows.items() if u == user_id]
        return [c for _at, c in sorted(mine, reverse=True)][:limit]

    async def branch_access(self, tenant_id: UUID, user_id: UUID) -> frozenset[UUID]:
        return self.access.get(user_id, frozenset())

    async def all_branch_access(self, tenant_id: UUID) -> dict[UUID, frozenset[UUID]]:
        return {user: branches for user, branches in self.access.items() if branches}

    async def set_branch_access(
        self, tenant_id: UUID, user_id: UUID, branches: frozenset[UUID], by: UUID, at: datetime
    ) -> None:
        self.access[user_id] = branches

    async def settings(self, tenant_id: UUID) -> ContactSettings:
        return self.saved_settings.get(tenant_id, ContactSettings(tenant_id=tenant_id))

    async def save_settings(self, settings: ContactSettings) -> None:
        self.saved_settings[settings.tenant_id] = settings

    async def add_change(self, entry: ChangeEntry) -> None:
        self.change_rows.append(entry)

    async def changes(
        self, tenant_id: UUID, contact_ids: Sequence[UUID], limit: int
    ) -> builtins.list[ChangeEntry]:
        found = [e for e in self.change_rows if e.contact_id in contact_ids]
        return sorted(found, key=lambda e: e.at, reverse=True)[:limit]

    async def greeted(
        self, tenant_id: UUID, contact_id: UUID, year: int, channel: str, at: datetime
    ) -> bool:
        if (contact_id, year) in self.greetings:
            return False
        self.greetings[(contact_id, year)] = None
        return True

    async def greeting_sent(
        self, tenant_id: UUID, contact_id: UUID, year: int, message_id: UUID | None
    ) -> None:
        self.greetings[(contact_id, year)] = message_id

    async def move(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        for key, alert in list(self.alert_rows.items()):
            if alert.contact_id == from_id:
                self.alert_rows[key] = replace(alert, contact_id=to_id)
        for key, entry in list(self.clinical_rows.items()):
            if entry.contact_id == from_id:
                self.clinical_rows[key] = replace(entry, contact_id=to_id)
