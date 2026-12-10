"""Contacts over HTTP: the people a client serves, their links to each other, merging two
records of one person, and a patient's medical part.

Looking needs `contacts.see`; adding, changing, deactivating, reactivating and links need
`contacts.change`; merging needs `contacts.merge`. The patient profile has its own
permissions, `contacts.patient_profile.see` and `contacts.patient_profile.change`. A
contact is never deleted. Intake's old patient routes keep their shapes and call the same
services.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.contacts.api.dependencies import ContactsClient, get_contacts
from connect.modules.contacts.api.permissions import (
    CHANGE,
    CHANGE_PROFILE,
    MERGE,
    SEE,
    SEE_PROFILE,
)
from connect.modules.contacts.domain.people import (
    Address,
    ChannelConsent,
    Link,
    Merge,
    PatientExtras,
    PatientProfile,
    Person,
)
from connect.platform.common.errors import NotFoundError
from connect.platform.common.time import utcnow
from connect.platform.security.catalog import (
    CONTACTS_IDENTITY_UNLOCK,
    CONTACTS_PATIENT_PROFILE_SEE,
)

router = APIRouter(prefix="/tenants/{tenant_id}/contacts", tags=["contacts"])

Client = Annotated[ContactsClient, Depends(get_contacts)]
Search = Annotated[str, Query(max_length=100)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]


class ContactAddressModel(BaseModel):
    kind: str = Field(default="", max_length=20)
    line1: str = Field(default="", max_length=120)
    line2: str = Field(default="", max_length=120)
    city: str = Field(default="", max_length=45)
    state: str = Field(default="", max_length=2)
    zip: str = Field(default="", max_length=10)
    county: str = Field(default="", max_length=55)
    notes: str = Field(default="", max_length=500)
    active: bool = True
    time_zone: str = Field(default="", max_length=40)
    """A code of the `time_zone` list, for this address."""


class ContactBody(BaseModel):
    """A contact as someone enters it. Codes come from the client's lists."""

    first_name: str = Field(max_length=45)
    last_name: str = Field(max_length=45)
    middle_name: str = Field(default="", max_length=45)
    title: str = Field(default="", max_length=20)
    suffix: str = Field(default="", max_length=20)
    dob: str = Field(default="", max_length=10)
    """The date of birth, as 2026-11-26 or 11/26/2026."""
    gender: str = Field(default="", max_length=20)
    marital_status: str = Field(default="", max_length=20)
    language: str = Field(default="", max_length=20)
    contact_methods: list[str] = Field(default_factory=list, max_length=10)
    phone: str = Field(default="", max_length=30)
    mobile: str = Field(default="", max_length=30)
    work_phone: str = Field(default="", max_length=30)
    email: str = Field(default="", max_length=125)
    address: str = Field(default="", max_length=120)
    address2: str = Field(default="", max_length=120)
    city: str = Field(default="", max_length=45)
    state: str = Field(default="", max_length=2)
    zip: str = Field(default="", max_length=10)
    county: str = Field(default="", max_length=55)
    time_zone: str = Field(default="", max_length=40)
    addresses: list[ContactAddressModel] = Field(default_factory=list, max_length=20)
    do_not_contact: bool = False
    do_not_text: bool = False
    do_not_email: bool = False
    do_not_call: bool = False
    """Do not contact on one channel only."""
    branch_id: UUID | None = None
    """The branch that serves the person, one of the organization's."""

    def person(self, tenant_id: UUID) -> Person:
        now = utcnow()
        values = self.model_dump(exclude={"allow_duplicate", "addresses", "contact_methods"})
        return Person(
            id=UUID(int=0),
            tenant_id=tenant_id,
            created_at=now,
            updated_at=now,
            contact_methods=tuple(self.contact_methods),
            addresses=tuple(Address(**address.model_dump()) for address in self.addresses),
            **values,
        )


class NewContactBody(ContactBody):
    allow_duplicate: bool = False
    """Add the contact even when it may be a second record of someone on file."""


class ContactConsentModel(BaseModel):
    text: bool
    call: bool
    email: bool
    call_written: bool = False
    """A written permission to call is on file (Medicare's supplier call rule)."""
    call_written_source: str = ""
    """signed_form, patient_link or paper."""
    call_wording_version: str = ""
    call_recorded_at: datetime | None = None

    @classmethod
    def of(cls, consent: ChannelConsent) -> ContactConsentModel:
        return cls(
            text=consent.text,
            call=consent.call,
            email=consent.email,
            call_written=consent.written_call_permission,
            call_written_source=consent.call_written_source,
            call_wording_version=consent.call_wording_version,
            call_recorded_at=consent.call_recorded_at,
        )


class CallConsentBody(BaseModel):
    call: bool
    written: bool = False
    """A written permission to call is on file."""
    source: str = Field(default="", max_length=20)
    """How it was given in writing: signed_form, patient_link or paper."""
    wording_version: str = Field(default="", max_length=40)


class ContactModel(BaseModel):
    id: UUID
    first_name: str
    last_name: str
    middle_name: str
    title: str
    suffix: str
    dob: str
    gender: str
    marital_status: str
    language: str
    contact_methods: list[str]
    phone: str
    mobile: str
    work_phone: str
    email: str
    address: str
    address2: str
    city: str
    state: str
    zip: str
    county: str
    time_zone: str
    addresses: list[ContactAddressModel]
    status: str
    do_not_contact: bool
    do_not_text: bool = False
    do_not_email: bool = False
    do_not_call: bool = False
    branch_id: UUID | None = None
    active: bool
    source: str
    """`person`, or `intake` when the Intake employee added the contact from a fax."""
    label: str
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime
    updated_by: UUID | None
    consent: ContactConsentModel | None = None
    """What the person agreed to, per channel. Given when one contact is read."""
    identity_locked: bool | None = None
    """The names and birth date are locked because a device is registered to the person.
    Given when one contact is read."""

    @classmethod
    def of(cls, person: Person, consent: ChannelConsent | None = None) -> ContactModel:
        values = asdict(person)
        for hidden in ("tenant_id", "legacy_id", "merged_into"):
            values.pop(hidden)
        return cls(
            **values,
            label=person.label,
            consent=ContactConsentModel.of(consent) if consent is not None else None,
        )


class ContactListResponse(BaseModel):
    contacts: list[ContactModel]
    total: int
    """How many contacts fit the search, across every page."""


class ContactAddResponse(BaseModel):
    contact: ContactModel | None
    """The contact added. None when it may be a second record of someone on file."""
    duplicates: list[ContactModel]
    """The records on file it may be a second of: the same last name and date of birth,
    and the same first name or a phone in common. Send again with `allow_duplicate` to add
    it anyway."""


class ContactLinkBody(BaseModel):
    linked_contact_id: UUID
    kind: str = Field(max_length=20)
    """A code of the `contact_link_kind` list: responsible party, emergency contact,
    guardian or other."""
    notes: str = Field(default="", max_length=500)
    relationship: str = Field(default="", max_length=20)
    """A code of the `contact_relationship` list: how the linked contact is related."""


class ContactLinkChangeBody(BaseModel):
    kind: str = Field(max_length=20)
    notes: str = Field(default="", max_length=500)
    relationship: str | None = Field(default=None, max_length=20)
    """Left out: the relationship on file stays."""


class ContactLinkModel(BaseModel):
    id: UUID
    contact_id: UUID
    linked_contact_id: UUID
    kind: str
    notes: str
    relationship: str = ""
    created_at: datetime
    created_by: UUID | None

    @classmethod
    def of(cls, link: Link) -> ContactLinkModel:
        values = asdict(link)
        for hidden in ("tenant_id", "source", "legacy_id"):
            values.pop(hidden)
        return cls(**values)


class ContactLinksResponse(BaseModel):
    links: list[ContactLinkModel]


class ContactMergeBody(BaseModel):
    merged_id: UUID
    """The second record, merged into the contact in the path."""


class ContactMergeModel(BaseModel):
    id: UUID
    kept_id: UUID
    merged_id: UUID
    merged_by: UUID
    merged_at: datetime

    @classmethod
    def of(cls, merge: Merge) -> ContactMergeModel:
        values = asdict(merge)
        values.pop("tenant_id")
        return cls(**values)


class ContactMergesResponse(BaseModel):
    merges: list[ContactMergeModel]


class PatientExtrasModel(BaseModel):
    """The patient details the old patient screens keep beside the medical part. Sealed
    with the profile and behind the same permissions."""

    ssn: str = Field(default="", max_length=11)
    legacy_ref: str = Field(default="", max_length=40)
    """The patient's id in an earlier system, as typed."""
    patient_group: str = Field(default="", max_length=20)
    ordering_doctor_id: UUID | None = None
    """A doctor of the directory."""
    technician_id: UUID | None = None
    """A user of the organization."""
    compliance_maker: str = Field(default="", max_length=40)
    compliance_type: str = Field(default="", max_length=20)
    compliance_setup_on: str = Field(default="", max_length=10)
    expected_due_date: str = Field(default="", max_length=10)
    scheduling_notes: str = Field(default="", max_length=1000)
    screening: dict[str, str] = Field(default_factory=dict[str, str])
    """The registration screening answers, by question key."""

    def extras(self) -> PatientExtras:
        return PatientExtras(**self.model_dump())

    @classmethod
    def of(cls, extras: PatientExtras) -> PatientExtrasModel:
        return cls.model_validate({**asdict(extras), "screening": dict(extras.screening)})


class PatientProfileBody(BaseModel):
    """The medical part of a contact who is a patient."""

    weight_lbs: float | None = None
    height_ft: int | None = None
    height_in: int | None = None
    death_date: str = Field(default="", max_length=10)
    race: str = Field(default="", max_length=20)
    ethnicity: str = Field(default="", max_length=80)
    notes: str = Field(default="", max_length=250)
    member_id: str = Field(default="", max_length=40)
    """A member id to find the patient by. Left empty: the one on file stays."""
    extra: PatientExtrasModel = Field(default_factory=PatientExtrasModel)

    def profile(self, contact_id: UUID, tenant_id: UUID) -> PatientProfile:
        values = self.model_dump(exclude={"extra"})
        return PatientProfile(
            contact_id=contact_id, tenant_id=tenant_id, extra=self.extra.extras(), **values
        )


class PatientProfileModel(BaseModel):
    contact_id: UUID
    weight_lbs: float | None
    height_ft: int | None
    height_in: int | None
    death_date: str
    race: str
    ethnicity: str
    notes: str
    member_id: str = ""
    extra: PatientExtrasModel = Field(default_factory=PatientExtrasModel)
    updated_at: datetime | None
    updated_by: UUID | None

    @classmethod
    def of(cls, profile: PatientProfile) -> PatientProfileModel:
        return cls(
            contact_id=profile.contact_id,
            weight_lbs=profile.weight_lbs,
            height_ft=profile.height_ft,
            height_in=profile.height_in,
            death_date=profile.death_date,
            race=profile.race,
            ethnicity=profile.ethnicity,
            notes=profile.notes,
            member_id=profile.member_id,
            extra=PatientExtrasModel.of(profile.extra),
            updated_at=profile.updated_at,
            updated_by=profile.updated_by,
        )


# ---- contacts --------------------------------------------------------------------------


@router.get("", **SEE)
async def list_contacts(
    client: Client,
    q: Search = "",
    inactive: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
    phone: Annotated[str, Query(max_length=30)] = "",
    member_id: Annotated[str, Query(max_length=40)] = "",
    order_number: Annotated[str, Query(max_length=40)] = "",
    branch_id: UUID | None = None,
    legacy_ref: Annotated[str, Query(max_length=40)] = "",
    order_external_id: Annotated[str, Query(max_length=60)] = "",
    tracking: Annotated[str, Query(max_length=60)] = "",
) -> ContactListResponse:
    """Newest first. A date in the search is a date of birth; each other word must be the
    person's first or last name, as written. `phone`, a policy's `member_id`, an
    `order_number`, the patient's id in an earlier system (`legacy_ref`, used only for a
    person allowed to see the patient profile), an order's id in an earlier system
    (`order_external_id`) and a shipment's `tracking` number narrow it; `branch_id` lists
    one branch's contacts. Only the contacts of
    the branches the person may see are listed (every branch when none are set for them).
    Merged records are not listed."""
    people, total = await client.contacts.search(
        client.tenant_id,
        query=q,
        include_inactive=inactive,
        limit=limit,
        offset=offset,
        phone=phone,
        member_id=member_id,
        order_number=order_number,
        branch_id=branch_id,
        user_id=client.user_id,
        legacy_ref=legacy_ref if await client.may(CONTACTS_PATIENT_PROFILE_SEE) else "",
        order_external_id=order_external_id,
        tracking=tracking,
    )
    return ContactListResponse(contacts=[ContactModel.of(p) for p in people], total=total)


@router.get("/{contact_id}", **SEE)
async def get_contact(contact_id: UUID, client: Client) -> ContactModel:
    """A merged record is read as the one it was merged into."""
    person = await client.contacts.existing(client.tenant_id, contact_id)
    consent = await client.contacts.consent(client.tenant_id, person.id)
    model = ContactModel.of(person, consent)
    model.identity_locked = await client.contacts.identity_locked(client.tenant_id, person.id)
    return model


@router.put("/{contact_id}/consent/call", **CHANGE)
async def record_contact_call_consent(
    contact_id: UUID, body: CallConsentBody, client: Client
) -> ContactModel:
    """A person records the contact's consent to calls and whether a written permission is
    on file, with how it was given and the wording version. Who and when are kept."""
    person = await client.contacts.existing(client.tenant_id, contact_id)
    consent = await client.contacts.record_call_consent(
        client.tenant_id,
        person.id,
        call=body.call,
        written=body.written,
        source=body.source,
        wording_version=body.wording_version,
        by=client.user_id,
    )
    if client.consent is not None:
        # Also kept in the contact's consent history.
        await client.consent.call_consent_recorded(
            client.tenant_id,
            person.id,
            call=body.call,
            written=body.written,
            source=body.source,
            wording_version=body.wording_version,
            by=client.user_id,
        )
    return ContactModel.of(person, consent)


@router.post("", **CHANGE)
async def add_contact(body: NewContactBody, client: Client) -> ContactAddResponse:
    added = await client.contacts.add(
        client.tenant_id,
        client.user_id,
        body.person(client.tenant_id),
        allow_duplicate=body.allow_duplicate,
    )
    return ContactAddResponse(
        contact=ContactModel.of(added.contact) if added.contact else None,
        duplicates=[ContactModel.of(person) for person in added.duplicates],
    )


@router.put("/{contact_id}", **CHANGE)
async def change_contact(contact_id: UUID, body: ContactBody, client: Client) -> ContactModel:
    """Once a device is registered to the person, their names and birth date change only
    for someone with `contacts.identity.unlock`."""
    person = await client.contacts.change(
        client.tenant_id,
        client.user_id,
        contact_id,
        body.person(client.tenant_id),
        override_lock=await client.may(CONTACTS_IDENTITY_UNLOCK),
    )
    return ContactModel.of(person)


@router.post("/{contact_id}/deactivate", **CHANGE)
async def deactivate_contact(contact_id: UUID, client: Client) -> ContactModel:
    """Refused while the person has an open order."""
    person = await client.contacts.set_active(client.tenant_id, client.user_id, contact_id, False)
    return ContactModel.of(person)


@router.post("/{contact_id}/reactivate", **CHANGE)
async def reactivate_contact(contact_id: UUID, client: Client) -> ContactModel:
    person = await client.contacts.set_active(client.tenant_id, client.user_id, contact_id, True)
    return ContactModel.of(person)


# ---- links -----------------------------------------------------------------------------


@router.get("/{contact_id}/links", **SEE)
async def list_contact_links(contact_id: UUID, client: Client) -> ContactLinksResponse:
    """Every link from or to the contact, oldest first."""
    links = await client.contacts.links(client.tenant_id, contact_id)
    return ContactLinksResponse(links=[ContactLinkModel.of(link) for link in links])


@router.post("/{contact_id}/links", **CHANGE)
async def add_contact_link(
    contact_id: UUID, body: ContactLinkBody, client: Client
) -> ContactLinkModel:
    link = await client.contacts.add_link(
        client.tenant_id,
        client.user_id,
        contact_id,
        body.linked_contact_id,
        body.kind,
        body.notes,
        relationship=body.relationship,
    )
    return ContactLinkModel.of(link)


@router.put("/{contact_id}/links/{link_id}", **CHANGE)
async def change_contact_link(
    contact_id: UUID, link_id: UUID, body: ContactLinkChangeBody, client: Client
) -> ContactLinkModel:
    link = await client.contacts.change_link(
        client.tenant_id, contact_id, link_id, body.kind, body.notes, body.relationship
    )
    return ContactLinkModel.of(link)


@router.delete("/{contact_id}/links/{link_id}", **CHANGE)
async def remove_contact_link(
    contact_id: UUID, link_id: UUID, client: Client
) -> ContactLinksResponse:
    await client.contacts.remove_link(client.tenant_id, contact_id, link_id)
    links = await client.contacts.links(client.tenant_id, contact_id)
    return ContactLinksResponse(links=[ContactLinkModel.of(link) for link in links])


# ---- merging ---------------------------------------------------------------------------


@router.post("/{contact_id}/merge", **MERGE)
async def merge_contact(contact_id: UUID, body: ContactMergeBody, client: Client) -> ContactModel:
    """Merge the record `merged_id` into this contact. It stays on file, inactive, and is
    read as this contact from then on. Its links move here, and so does its patient profile
    when this contact has none. The records other modules keep for it follow."""
    person = await client.contacts.merge(
        client.tenant_id, client.user_id, contact_id, body.merged_id
    )
    return ContactModel.of(person)


@router.get("/{contact_id}/merges", **SEE)
async def list_contact_merges(contact_id: UUID, client: Client) -> ContactMergesResponse:
    """Every merge into this contact or of it, newest first."""
    merges = await client.contacts.merges(client.tenant_id, contact_id)
    return ContactMergesResponse(merges=[ContactMergeModel.of(merge) for merge in merges])


# ---- the patient profile ---------------------------------------------------------------


@router.get("/{contact_id}/patient-profile", **SEE_PROFILE)
async def get_patient_profile(contact_id: UUID, client: Client) -> PatientProfileModel:
    profile = await client.profiles.get(client.tenant_id, contact_id)
    if profile is None:
        raise NotFoundError("this contact has no patient profile")
    return PatientProfileModel.of(profile)


@router.put("/{contact_id}/patient-profile", **CHANGE_PROFILE)
async def put_patient_profile(
    contact_id: UUID, body: PatientProfileBody, client: Client
) -> PatientProfileModel:
    before = await client.profiles.get(client.tenant_id, contact_id)
    profile = await client.profiles.put(
        client.tenant_id, client.user_id, contact_id, body.profile(contact_id, client.tenant_id)
    )
    await client.contacts.journal(
        client.tenant_id,
        profile.contact_id,
        "profile",
        _journaled(before),
        _journaled(profile),
        _PROFILE_FIELDS,
        by=client.user_id,
    )
    return PatientProfileModel.of(profile)


_PROFILE_FIELDS = (
    "weight_lbs",
    "height_ft",
    "height_in",
    "death_date",
    "race",
    "ethnicity",
    "notes",
    "member_id",
    "ssn_on_file",
    "legacy_ref",
    "patient_group",
    "ordering_doctor_id",
    "technician_id",
    "compliance_maker",
    "compliance_type",
    "compliance_setup_on",
    "expected_due_date",
    "scheduling_notes",
)


def _journaled(profile: PatientProfile | None) -> dict[str, object]:
    """The profile as its history keeps it: the extras side by side, the SSN only as
    whether one is on file."""
    if profile is None:
        return {}
    values: dict[str, object] = {**asdict(profile), **asdict(profile.extra)}
    values["ssn_on_file"] = "Yes" if profile.extra.ssn else "No"
    for hidden in ("ssn", "screening", "extra", "held"):
        values.pop(hidden, None)
    return values
