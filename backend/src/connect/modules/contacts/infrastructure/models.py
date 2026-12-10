"""Contacts tables. They live in the tenant's own database.

Until wave 1, step 5 the people were Intake's `intake_patients` (t_0022 renamed it). Their
sealed values are still bound to where they were first written ("intake_patients"), so rows
written before the move open unchanged. Other modules keep a contact's id (Intake's cases,
orders and opportunities keep `patient_id`) without a foreign key: no module's table points
into another's.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Integer, LargeBinary, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class ContactPersonRow(Base):
    """A contact. Names, the birth date and how to reach the person are sealed in
    `details_sealed`; keyed fingerprints of the names and the birth date find a row without
    opening it."""

    __tablename__ = "contacts_people"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    details_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    first_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    last_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    dob_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    consent_text: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    consent_call: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    consent_email: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    contact_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    do_not_contact: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    do_not_text: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    do_not_email: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    do_not_call: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    phones_indexed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    merged_into: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class PatientProfileRow(Base):
    """The medical part of a contact who is a patient, sealed. `details_sealed` is empty for
    a row t_0022 made only to carry the member id fingerprint of a patient written before
    the move; that patient's medical part is then still in the contact's sealed details,
    and moves here on its next save."""

    __tablename__ = "contacts_patient_profiles"

    contact_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    details_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    member_hash: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    legacy_hash: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    """A keyed fingerprint of the patient's id in an earlier system, to find them by it
    (t_0085)."""
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ContactLinkRow(Base):
    """One contact linked to another (responsible party, emergency contact, guardian or
    other)."""

    __tablename__ = "contacts_links"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    linked_contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    relationship: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="person")
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class ContactMergeRow(Base):
    """One merge, with the merged record as it was, sealed."""

    __tablename__ = "contacts_merges"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kept_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    merged_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    merged_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    merged_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    snapshot_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)


class ContactPhonePrintRow(Base):
    """A keyed fingerprint of one of a contact's phone numbers (10 digits), so a contact is
    found by a number without opening every row (t_0079)."""

    __tablename__ = "contacts_phone_prints"

    contact_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    print: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)


class ContactAlertRow(Base):
    """A short warning at the top of a contact's record; its words are sealed."""

    __tablename__ = "contacts_alerts"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    text_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ContactClinicalRow(Base):
    """One allergy or disease of a patient; everything but its kind is sealed."""

    __tablename__ = "contacts_clinical"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    details_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    alert: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ContactRecentRow(Base):
    """A contact a person opened, and when they last did."""

    __tablename__ = "contacts_recent"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    user_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    contact_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    opened_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class ContactBranchAccessRow(Base):
    """A branch whose contacts a person sees in searches. A person with none sees all."""

    __tablename__ = "contacts_branch_access"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    user_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    branch_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ContactSettingsRow(Base):
    __tablename__ = "contacts_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    birthday_greetings: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    birthday_channel: Mapped[str] = mapped_column(Text, nullable=False)
    lock_identity: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ContactChangeRow(Base):
    """Who changed which fields of a contact's record and when. The field names are plain;
    their values before and after are sealed. Only ever added."""

    __tablename__ = "contacts_changes"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    part: Mapped[str] = mapped_column(Text, nullable=False)
    fields: Mapped[str] = mapped_column(Text, nullable=False)
    changes_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    changed_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    changed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ContactGreetingRow(Base):
    """A birthday greeting sent to a contact in a year: at most one."""

    __tablename__ = "contacts_greetings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    contact_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    message_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    sent_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class ContactConsentEventRow(Base):
    """One time a person agreed to, or withdrew from, contact on one channel for one
    purpose (t_0090). The address it was given for is sealed. Never deleted; only the
    revocation columns are written after it is added."""

    __tablename__ = "contacts_consent_events"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    given_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    recorded_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    wording_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    wording_version: Mapped[str] = mapped_column(Text, nullable=False, default="")
    evidence_document_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    evidence_recording_ref: Mapped[str] = mapped_column(Text, nullable=False, default="")
    organization: Mapped[str] = mapped_column(Text, nullable=False, default="")
    address_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    ai_disclosure: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    recording_consent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    revoked_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    revoked_how: Mapped[str] = mapped_column(Text, nullable=False, default="")
    revoked_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ContactOutboundSettingRow(Base):
    """The organization's "outbound to people who did not ask" and who confirmed its own
    legal review (t_0090). One row per organization; none means off."""

    __tablename__ = "contacts_outbound_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    unasked_outbound: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    confirmed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    confirmed_by_email: Mapped[str] = mapped_column(Text, nullable=False, default="")
    confirmed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    wording_version: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
