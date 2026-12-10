"""A client's contacts, their patient profiles, links and merges in the tenant's database.

Moved from Intake's store in wave 1, step 5. The sealed details and contact columns are
still bound to "intake_patients", where rows were first written, and the fingerprints keep
their purposes, so every row written before the move opens and is found as before.

Before the move one sealed value held a patient's whole record, medical part included. Such
a row is read as it is: the contact takes its own fields and the profile takes the medical
ones. Its next save writes the medical part to `contacts_patient_profiles` and leaves only
the contact's fields in the contact's sealed details.
"""

from __future__ import annotations

import builtins
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, fields, replace
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import ColumnElement, delete, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.contacts.application.ports import ANY, Scope
from connect.modules.contacts.domain.people import (
    Address,
    ChannelConsent,
    ContactSource,
    Link,
    Merge,
    PatientExtras,
    PatientProfile,
    Person,
    Search,
    identifier_key,
    words,
)
from connect.modules.contacts.infrastructure.models import (
    ContactLinkRow,
    ContactMergeRow,
    ContactPersonRow,
    ContactPhonePrintRow,
    PatientProfileRow,
)
from connect.platform.common.errors import ConflictError
from connect.platform.common.time import utcnow
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

# Where the people's sealed values were first written. Kept so that rows sealed before the
# table was renamed still open.
_SEALED_AT = "intake_patients"
_NAME = b"patient.name"
_DOB = b"patient.dob"
_MEMBER = b"patient.member"
_LEGACY_REF = b"patient.legacy_ref"
_PHONE = b"contact.phone"

# The fields of a person kept in its sealed details.
_DETAIL_FIELDS: tuple[str, ...] = (
    "first_name",
    "last_name",
    "dob",
    "middle_name",
    "title",
    "suffix",
    "gender",
    "marital_status",
    "language",
    "contact_methods",
    "phone",
    "mobile",
    "work_phone",
    "email",
    "address",
    "address2",
    "city",
    "state",
    "zip",
    "county",
    "time_zone",
    "addresses",
    "status",
)

# What a patient's sealed details held before the move besides the contact's own fields:
# the medical part, and what Intake still keeps in the profile.
_OLD_PROFILE_FIELDS = ("weight_lbs", "height_ft", "height_in", "death_date", "race", "ethnicity")
_OLD_HELD_FIELDS = ("legacy_id", "payer_name", "group_number", "contacts", "insurances")
_OLD_FIELDS = (*_OLD_PROFILE_FIELDS, *_OLD_HELD_FIELDS, "custom", "member_id")
_ADDRESS_FIELDS = frozenset(item.name for item in fields(Address))


def _source(value: str) -> ContactSource:
    return "intake" if value == "intake" else "legacy" if value == "legacy" else "person"


def _address(data: object) -> Address:
    if not isinstance(data, Mapping):
        return Address()
    values = {k: v for k, v in cast(Mapping[str, object], data).items() if k in _ADDRESS_FIELDS}
    return Address(**cast(Any, values))


def _details(cipher: FieldCipher, row: ContactPersonRow) -> dict[str, object]:
    raw = cipher.open(bytes(row.details_sealed), place(_SEALED_AT, "details", row.id))
    return cast(dict[str, object], json.loads(raw))


def _person(row: ContactPersonRow, data: Mapping[str, object]) -> Person:
    values: dict[str, object] = {key: data[key] for key in _DETAIL_FIELDS if key in data}
    values["contact_methods"] = tuple(
        str(method) for method in cast(Sequence[object], values.get("contact_methods") or ())
    )
    values["addresses"] = tuple(
        _address(item) for item in cast(Sequence[object], values.get("addresses") or ())
    )
    return Person(
        id=row.id,
        tenant_id=row.tenant_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
        # A patient written before the move kept do-not-disturb in its sealed details.
        do_not_contact=row.do_not_contact or data.get("do_not_disturb") is True,
        do_not_text=row.do_not_text,
        do_not_email=row.do_not_email,
        do_not_call=row.do_not_call,
        branch_id=row.branch_id,
        active=row.active,
        source=_source(row.source),
        legacy_id=row.legacy_id,
        merged_into=row.merged_into,
        created_by=row.created_by,
        updated_by=row.updated_by,
        **cast(Any, values),
    )


def _person_values(person: Person, cipher: FieldCipher) -> dict[str, Any]:
    details = {key: value for key, value in asdict(person).items() if key in _DETAIL_FIELDS}
    return {
        "tenant_id": person.tenant_id,
        "details_sealed": cipher.seal(json.dumps(details), place(_SEALED_AT, "details", person.id)),
        "first_hash": cipher.lookup(words(person.first_name), _NAME),
        "last_hash": cipher.lookup(words(person.last_name), _NAME),
        "dob_hash": cipher.lookup(person.dob, _DOB),
        "do_not_contact": person.do_not_contact,
        "do_not_text": person.do_not_text,
        "do_not_email": person.do_not_email,
        "do_not_call": person.do_not_call,
        "branch_id": person.branch_id,
        "phones_indexed": True,
        "active": person.active,
        "source": person.source,
        "legacy_id": person.legacy_id,
        "merged_into": person.merged_into,
        "created_by": person.created_by,
        "updated_at": person.updated_at,
        "updated_by": person.updated_by,
    }


def _old_profile(
    data: Mapping[str, object], contact_id: UUID, tenant_id: UUID
) -> PatientProfile | None:
    """The medical part of a patient written before the move, from its sealed details. None
    when it had none."""
    if not any(data.get(key) not in (None, "", [], ()) for key in _OLD_FIELDS):
        return None
    weight, feet, inches = data.get("weight_lbs"), data.get("height_ft"), data.get("height_in")
    return PatientProfile(
        contact_id=contact_id,
        tenant_id=tenant_id,
        weight_lbs=None if weight is None else float(cast(Any, weight)),
        height_ft=None if feet is None else int(cast(Any, feet)),
        height_in=None if inches is None else int(cast(Any, inches)),
        death_date=str(data.get("death_date") or ""),
        race=str(data.get("race") or ""),
        ethnicity=str(data.get("ethnicity") or ""),
        notes=str(data.get("custom") or ""),
        member_id=str(data.get("member_id") or ""),
        held={key: data[key] for key in _OLD_HELD_FIELDS if key in data},
    )


def _profile_json(profile: PatientProfile) -> str:
    return json.dumps(
        {
            "weight_lbs": profile.weight_lbs,
            "height_ft": profile.height_ft,
            "height_in": profile.height_in,
            "death_date": profile.death_date,
            "race": profile.race,
            "ethnicity": profile.ethnicity,
            "notes": profile.notes,
            "member_id": profile.member_id,
            "held": dict(profile.held),
            "extra": _extras_json(profile.extra),
        }
    )


def _extras_json(extras: PatientExtras) -> dict[str, object]:
    values = asdict(extras)
    for key in ("ordering_doctor_id", "technician_id"):
        values[key] = str(values[key]) if values[key] else None
    values["screening"] = dict(extras.screening)
    return values


def _extras(data: object) -> PatientExtras:
    if not isinstance(data, Mapping):
        return PatientExtras()
    values = cast(Mapping[str, object], data)
    screening = values.get("screening")

    def text(key: str) -> str:
        return str(values.get(key) or "")

    return PatientExtras(
        ssn=text("ssn"),
        legacy_ref=text("legacy_ref"),
        patient_group=text("patient_group"),
        ordering_doctor_id=_uuid_or_none(values.get("ordering_doctor_id")),
        technician_id=_uuid_or_none(values.get("technician_id")),
        compliance_maker=text("compliance_maker"),
        compliance_type=text("compliance_type"),
        compliance_setup_on=text("compliance_setup_on"),
        expected_due_date=text("expected_due_date"),
        scheduling_notes=text("scheduling_notes"),
        screening=(
            {str(k): str(v) for k, v in cast(Mapping[object, object], screening).items()}
            if isinstance(screening, Mapping)
            else {}
        ),
    )


def _profile(row: PatientProfileRow, data: Mapping[str, object]) -> PatientProfile:
    weight, feet, inches = data.get("weight_lbs"), data.get("height_ft"), data.get("height_in")
    held = data.get("held")
    return PatientProfile(
        contact_id=row.contact_id,
        tenant_id=row.tenant_id,
        weight_lbs=None if weight is None else float(cast(Any, weight)),
        height_ft=None if feet is None else int(cast(Any, feet)),
        height_in=None if inches is None else int(cast(Any, inches)),
        death_date=str(data.get("death_date") or ""),
        race=str(data.get("race") or ""),
        ethnicity=str(data.get("ethnicity") or ""),
        notes=str(data.get("notes") or ""),
        member_id=str(data.get("member_id") or ""),
        held=dict(cast(Mapping[str, object], held)) if isinstance(held, Mapping) else {},
        extra=_extras(data.get("extra")),
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


def _link(row: ContactLinkRow) -> Link:
    return Link(
        id=row.id,
        tenant_id=row.tenant_id,
        contact_id=row.contact_id,
        linked_contact_id=row.linked_contact_id,
        kind=row.kind,
        created_at=row.created_at,
        notes=row.notes,
        relationship=row.relationship,
        created_by=row.created_by,
        source=row.source,
        legacy_id=row.legacy_id,
    )


def _merge(row: ContactMergeRow) -> Merge:
    return Merge(
        id=row.id,
        tenant_id=row.tenant_id,
        kept_id=row.kept_id,
        merged_id=row.merged_id,
        merged_by=row.merged_by,
        merged_at=row.merged_at,
    )


class _Rows:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _cipher(self) -> FieldCipher:
        return await field_cipher(self._session)

    async def _person_row(self, tenant_id: UUID, contact_id: UUID) -> ContactPersonRow | None:
        return await self._session.scalar(
            select(ContactPersonRow)
            .where(ContactPersonRow.id == contact_id, ContactPersonRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )

    async def _profile_row(self, tenant_id: UUID, contact_id: UUID) -> PatientProfileRow | None:
        return await self._session.scalar(
            select(PatientProfileRow)
            .where(
                PatientProfileRow.contact_id == contact_id,
                PatientProfileRow.tenant_id == tenant_id,
            )
            .execution_options(populate_existing=True)
        )

    async def _write_profile(self, profile: PatientProfile) -> None:
        cipher = await self._cipher()
        member = identifier_key(profile.member_id)
        legacy = identifier_key(profile.extra.legacy_ref)
        values = {
            "tenant_id": profile.tenant_id,
            "details_sealed": cipher.seal(
                _profile_json(profile),
                place("contacts_patient_profiles", "details", profile.contact_id),
            ),
            "member_hash": cipher.lookup(member, _MEMBER) if member else None,
            "legacy_hash": cipher.lookup(legacy, _LEGACY_REF) if legacy else None,
            "updated_at": profile.updated_at or utcnow(),
            "updated_by": profile.updated_by,
        }
        if await self._profile_row(profile.tenant_id, profile.contact_id) is None:
            await self._session.execute(
                insert(PatientProfileRow).values(contact_id=profile.contact_id, **values)
            )
        else:
            await self._session.execute(
                update(PatientProfileRow)
                .where(
                    PatientProfileRow.contact_id == profile.contact_id,
                    PatientProfileRow.tenant_id == profile.tenant_id,
                )
                .values(**values)
            )

    async def _read_profile(self, tenant_id: UUID, contact_id: UUID) -> PatientProfile | None:
        row = await self._profile_row(tenant_id, contact_id)
        cipher = await self._cipher()
        if row is not None and row.details_sealed is not None:
            raw = cipher.open(
                bytes(row.details_sealed),
                place("contacts_patient_profiles", "details", contact_id),
            )
            return _profile(row, cast(Mapping[str, object], json.loads(raw)))
        person = await self._person_row(tenant_id, contact_id)
        if person is None:
            return None
        return _old_profile(_details(cipher, person), contact_id, tenant_id)


class SqlContactStore(_Rows):
    async def get(self, tenant_id: UUID, contact_id: UUID) -> Person | None:
        row = await self._person_row(tenant_id, contact_id)
        if row is None:
            return None
        return _person(row, _details(await self._cipher(), row))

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
        cipher = await self._cipher()
        where: list[ColumnElement[bool]] = [
            ContactPersonRow.tenant_id == tenant_id,
            ContactPersonRow.merged_into.is_(None),
        ]
        if scope.ids is not None:
            where.append(ContactPersonRow.id.in_(list(scope.ids)))
        if scope.phone:
            where.append(
                ContactPersonRow.id.in_(
                    select(ContactPhonePrintRow.contact_id).where(
                        ContactPhonePrintRow.tenant_id == tenant_id,
                        ContactPhonePrintRow.print.in_(cipher.lookups(scope.phone, _PHONE)),
                    )
                )
            )
        if scope.branch_id is not None:
            where.append(ContactPersonRow.branch_id == scope.branch_id)
        if scope.branches is not None:
            where.append(
                or_(
                    ContactPersonRow.branch_id.is_(None),
                    ContactPersonRow.branch_id.in_(list(scope.branches)),
                )
            )
        if not include_inactive:
            where.append(ContactPersonRow.active.is_(True))
        if search.dob:
            where.append(ContactPersonRow.dob_hash.in_(cipher.lookups(search.dob, _DOB)))
        for name in search.names:
            prints = cipher.lookups(name, _NAME)
            where.append(
                or_(ContactPersonRow.first_hash.in_(prints), ContactPersonRow.last_hash.in_(prints))
            )
        total = await self._session.scalar(
            select(func.count()).select_from(ContactPersonRow).where(*where)
        )
        rows = await self._session.scalars(
            select(ContactPersonRow)
            .where(*where)
            .order_by(ContactPersonRow.created_at.desc(), ContactPersonRow.id.desc())
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_person(row, _details(cipher, row)) for row in rows], int(total or 0)

    async def named(
        self, tenant_id: UUID, *, names: Sequence[str], dob: str, last_name_only: bool = False
    ) -> builtins.list[Person]:
        cipher = await self._cipher()
        prints = [
            fingerprint
            for name in names
            if words(name)
            for fingerprint in cipher.lookups(words(name), _NAME)
        ]
        if not dob or not prints:
            return []
        named = ContactPersonRow.last_hash.in_(prints)
        if not last_name_only:
            named = named | ContactPersonRow.first_hash.in_(prints)
        rows = await self._session.scalars(
            select(ContactPersonRow)
            .where(
                ContactPersonRow.tenant_id == tenant_id,
                ContactPersonRow.merged_into.is_(None),
                ContactPersonRow.dob_hash.in_(cipher.lookups(dob, _DOB)),
                named,
            )
            .limit(25)
            .execution_options(populate_existing=True)
        )
        return [_person(row, _details(cipher, row)) for row in rows]

    async def add(self, person: Person) -> None:
        values = _person_values(person, await self._cipher())
        await self._session.execute(
            insert(ContactPersonRow).values(id=person.id, created_at=person.created_at, **values)
        )
        await self._write_phones(person)

    async def _write_phones(self, person: Person) -> None:
        cipher = await self._cipher()
        await self._session.execute(
            delete(ContactPhonePrintRow).where(ContactPhonePrintRow.contact_id == person.id)
        )
        prints = {cipher.lookup(number, _PHONE) for number in person.phones if number}
        if prints:
            await self._session.execute(
                insert(ContactPhonePrintRow),
                [
                    {"contact_id": person.id, "print": value, "tenant_id": person.tenant_id}
                    for value in prints
                ],
            )

    async def born_on(self, tenant_id: UUID, dates: Sequence[str]) -> builtins.list[Person]:
        cipher = await self._cipher()
        prints = [value for day in dates for value in cipher.lookups(day, _DOB)]
        if not prints:
            return []
        rows = await self._session.scalars(
            select(ContactPersonRow)
            .where(
                ContactPersonRow.tenant_id == tenant_id,
                ContactPersonRow.merged_into.is_(None),
                ContactPersonRow.active.is_(True),
                ContactPersonRow.dob_hash.in_(prints),
            )
            .execution_options(populate_existing=True)
        )
        return [_person(row, _details(cipher, row)) for row in rows]

    async def index_phones(self, tenant_id: UUID, limit: int) -> int:
        """Rows saved before phone fingerprints were kept get theirs now."""
        cipher = await self._cipher()
        rows = list(
            await self._session.scalars(
                select(ContactPersonRow)
                .where(
                    ContactPersonRow.tenant_id == tenant_id,
                    ContactPersonRow.phones_indexed.is_(False),
                )
                .limit(limit)
                .execution_options(populate_existing=True)
            )
        )
        for row in rows:
            await self._write_phones(_person(row, _details(cipher, row)))
        if rows:
            await self._session.execute(
                update(ContactPersonRow)
                .where(ContactPersonRow.id.in_([row.id for row in rows]))
                .values(phones_indexed=True)
            )
        return len(rows)

    async def save(self, person: Person) -> None:
        row = await self._person_row(person.tenant_id, person.id)
        if row is None:
            return
        await self._keep_old_profile(row)
        await self._session.execute(
            update(ContactPersonRow)
            .where(ContactPersonRow.id == person.id, ContactPersonRow.tenant_id == person.tenant_id)
            .values(**_person_values(person, await self._cipher()))
        )
        await self._write_phones(person)

    async def _keep_old_profile(self, row: ContactPersonRow) -> None:
        """Before a patient written before the move loses its old sealed details, its medical
        part goes to the profiles table, unless it is there already."""
        profile_row = await self._profile_row(row.tenant_id, row.id)
        if profile_row is not None and profile_row.details_sealed is not None:
            return
        found = _old_profile(_details(await self._cipher(), row), row.id, row.tenant_id)
        if found is not None:
            await self._write_profile(found)

    async def consent(self, tenant_id: UUID, contact_id: UUID) -> ChannelConsent:
        row = await self._person_row(tenant_id, contact_id)
        if row is None:
            return ChannelConsent()
        if row.contact_sealed is None:
            return ChannelConsent(call=row.consent_call)
        cipher = await self._cipher()
        contact = json.loads(
            cipher.open(bytes(row.contact_sealed), place(_SEALED_AT, "contact", row.id))
        )
        return ChannelConsent(
            text=row.consent_text,
            call=row.consent_call,
            email=row.consent_email,
            phone=str(contact.get("phone", "")),
            email_address=str(contact.get("email", "")),
            call_written=bool(contact.get("call_written", False)),
            call_written_source=str(contact.get("call_written_source", "")),
            call_wording_version=str(contact.get("call_wording_version", "")),
            call_recorded_by=_uuid_or_none(contact.get("call_recorded_by")),
            call_recorded_at=_time_or_none(contact.get("call_recorded_at")),
        )

    async def save_consent(
        self, tenant_id: UUID, contact_id: UUID, consent: ChannelConsent
    ) -> None:
        cipher = await self._cipher()
        await self._session.execute(
            update(ContactPersonRow)
            .where(ContactPersonRow.id == contact_id, ContactPersonRow.tenant_id == tenant_id)
            .values(
                consent_text=consent.text,
                consent_call=consent.call,
                consent_email=consent.email,
                contact_sealed=cipher.seal(
                    json.dumps(_consent_sealed(consent)),
                    place(_SEALED_AT, "contact", contact_id),
                ),
                updated_at=utcnow(),
            )
        )

    # ---- links --------------------------------------------------------------------------

    async def links(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Link]:
        rows = await self._session.scalars(
            select(ContactLinkRow)
            .where(
                ContactLinkRow.tenant_id == tenant_id,
                or_(
                    ContactLinkRow.contact_id == contact_id,
                    ContactLinkRow.linked_contact_id == contact_id,
                ),
            )
            .order_by(ContactLinkRow.created_at, ContactLinkRow.id)
            .execution_options(populate_existing=True)
        )
        return [_link(row) for row in rows]

    async def get_link(self, tenant_id: UUID, link_id: UUID) -> Link | None:
        row = await self._session.scalar(
            select(ContactLinkRow)
            .where(ContactLinkRow.id == link_id, ContactLinkRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _link(row) if row else None

    async def _same_link(self, link: Link) -> UUID | None:
        return await self._session.scalar(
            select(ContactLinkRow.id).where(
                ContactLinkRow.tenant_id == link.tenant_id,
                ContactLinkRow.contact_id == link.contact_id,
                ContactLinkRow.linked_contact_id == link.linked_contact_id,
                ContactLinkRow.kind == link.kind,
                ContactLinkRow.id != link.id,
            )
        )

    async def add_link(self, link: Link) -> None:
        if await self._same_link(link) is not None:
            raise ConflictError("these two contacts are already linked that way")
        values = asdict(link)
        await self._session.execute(insert(ContactLinkRow).values(**values))

    async def save_link(self, link: Link) -> None:
        if await self._same_link(link) is not None:
            raise ConflictError("these two contacts are already linked that way")
        await self._session.execute(
            update(ContactLinkRow)
            .where(ContactLinkRow.id == link.id, ContactLinkRow.tenant_id == link.tenant_id)
            .values(kind=link.kind, notes=link.notes, relationship=link.relationship)
        )

    async def delete_link(self, tenant_id: UUID, link_id: UUID) -> None:
        await self._session.execute(
            delete(ContactLinkRow).where(
                ContactLinkRow.id == link_id, ContactLinkRow.tenant_id == tenant_id
            )
        )

    async def move_links(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        for link in await self.links(tenant_id, from_id):
            contact_id = to_id if link.contact_id == from_id else link.contact_id
            linked_id = to_id if link.linked_contact_id == from_id else link.linked_contact_id
            moved = Link(
                id=link.id,
                tenant_id=tenant_id,
                contact_id=contact_id,
                linked_contact_id=linked_id,
                kind=link.kind,
                created_at=link.created_at,
            )
            if contact_id == linked_id or await self._same_link(moved) is not None:
                await self.delete_link(tenant_id, link.id)
                continue
            await self._session.execute(
                update(ContactLinkRow)
                .where(ContactLinkRow.id == link.id, ContactLinkRow.tenant_id == tenant_id)
                .values(contact_id=contact_id, linked_contact_id=linked_id)
            )

    # ---- merges -------------------------------------------------------------------------

    async def add_merge(self, merge: Merge, snapshot: Person) -> None:
        cipher = await self._cipher()
        await self._session.execute(
            insert(ContactMergeRow).values(
                **asdict(merge),
                snapshot_sealed=cipher.seal(
                    json.dumps(asdict(snapshot), default=str),
                    place("contacts_merges", "snapshot", merge.id),
                ),
            )
        )

    async def merges(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Merge]:
        rows = await self._session.scalars(
            select(ContactMergeRow)
            .where(
                ContactMergeRow.tenant_id == tenant_id,
                or_(ContactMergeRow.kept_id == contact_id, ContactMergeRow.merged_id == contact_id),
            )
            .order_by(ContactMergeRow.merged_at.desc(), ContactMergeRow.id)
        )
        return [_merge(row) for row in rows]


class SqlProfileStore(_Rows):
    async def get(self, tenant_id: UUID, contact_id: UUID) -> PatientProfile | None:
        return await self._read_profile(tenant_id, contact_id)

    async def save(self, profile: PatientProfile) -> None:
        await self._write_profile(profile)

    async def with_member(self, tenant_id: UUID, member_id: str) -> builtins.list[UUID]:
        member = identifier_key(member_id)
        if not member:
            return []
        cipher = await self._cipher()
        found = await self._session.scalars(
            select(PatientProfileRow.contact_id)
            .where(
                PatientProfileRow.tenant_id == tenant_id,
                PatientProfileRow.member_hash.in_(cipher.lookups(member, _MEMBER)),
            )
            .limit(25)
        )
        return list(found)

    async def move(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        if await self._read_profile(tenant_id, to_id) is not None:
            return
        moved = await self._read_profile(tenant_id, from_id)
        if moved is None:
            return
        await self._session.execute(
            delete(PatientProfileRow).where(
                PatientProfileRow.contact_id == from_id, PatientProfileRow.tenant_id == tenant_id
            )
        )
        await self._write_profile(replace(moved, contact_id=to_id, updated_at=utcnow()))

    async def with_legacy_ref(self, tenant_id: UUID, legacy_ref: str) -> builtins.list[UUID]:
        legacy = identifier_key(legacy_ref)
        if not legacy:
            return []
        cipher = await self._cipher()
        found = await self._session.scalars(
            select(PatientProfileRow.contact_id)
            .where(
                PatientProfileRow.tenant_id == tenant_id,
                PatientProfileRow.legacy_hash.in_(cipher.lookups(legacy, _LEGACY_REF)),
            )
            .limit(25)
        )
        return list(found)


def _consent_sealed(consent: ChannelConsent) -> dict[str, object]:
    """What is sealed with the consent: the number and address it was given for, and how
    the consent to calls was recorded (in writing or not, how, the wording version, who
    recorded it and when)."""
    sealed: dict[str, object] = {"phone": consent.phone, "email": consent.email_address}
    if consent.call_recorded_at is not None or consent.call_written:
        sealed.update(
            call_written=consent.call_written,
            call_written_source=consent.call_written_source,
            call_wording_version=consent.call_wording_version,
            call_recorded_by=str(consent.call_recorded_by) if consent.call_recorded_by else "",
            call_recorded_at=(
                consent.call_recorded_at.isoformat() if consent.call_recorded_at else ""
            ),
        )
    return sealed


def _uuid_or_none(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def _time_or_none(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None
