"""The referral portal's tables, in the client's own database (t_0079). A facility and a
branch are named by id, with no foreign key into another module's table. Emails typed at
the sign-in and caller addresses are kept only as keyed fingerprints; a registration (the
patient's details and the files' names) is sealed."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    LargeBinary,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class ReferralPortalSettingsRow(Base):
    __tablename__ = "referral_portal_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    welcome: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ReferralPortalLocationRow(Base):
    __tablename__ = "referral_portal_locations"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    branch_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    listed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    services: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ReferralUserRow(Base):
    __tablename__ = "referral_users"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    place_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    first_name: Mapped[str] = mapped_column(Text, nullable=False)
    last_name: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    phone: Mapped[str] = mapped_column(Text, nullable=False, default="")
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    invited_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    invite_sent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_sign_in_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    disabled_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    disabled_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ReferralChallengeRow(Base):
    __tablename__ = "referral_challenges"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    address_lookup: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    user_id: Mapped[UUID | None] = mapped_column(
        _ID, ForeignKey("referral_users.id"), nullable=True
    )
    code_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    send_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    tries: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    used_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class ReferralSessionRow(Base):
    __tablename__ = "referral_sessions"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    user_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("referral_users.id"), nullable=False)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class ReferralSignInEventRow(Base):
    __tablename__ = "referral_sign_in_events"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    address_lookup: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    caller_lookup: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class ReferralSubmissionRow(Base):
    __tablename__ = "referral_submissions"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("referral_users.id"), nullable=False)
    place_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    details_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    service: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    handed_over_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    fax_ids: Mapped[list[UUID]] = mapped_column(ARRAY(_ID), nullable=False, default=list)
    case_ids: Mapped[list[UUID]] = mapped_column(ARRAY(_ID), nullable=False, default=list)
    problem: Mapped[str] = mapped_column(Text, nullable=False, default="")
    declined_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    declined_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    decline_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class ReferralSubmissionFileRow(Base):
    __tablename__ = "referral_submission_files"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    submission_id: Mapped[UUID] = mapped_column(
        _ID, ForeignKey("referral_submissions.id"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    content_type: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
