"""The professionals' portal tables, in the tenant's own database (t_0083). A directory
entry, an order, a paper and a document are named by id with no foreign key into another
module's table. A member's phone and email are sealed, with keyed fingerprints."""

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


class ProMemberRow(Base):
    __tablename__ = "pro_members"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    directory_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    email_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    email_lookup: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    mobile_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    mobile_lookup: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    npi: Mapped[str] = mapped_column(Text, nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    pin_hash: Mapped[str] = mapped_column(Text, nullable=False, default="")
    pin_set_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    pin_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pin_locked_until: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    last_sign_in_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ProChallengeRow(Base):
    __tablename__ = "pro_challenges"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    address_kind: Mapped[str] = mapped_column(Text, nullable=False)
    address_lookup: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    code_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    member_id: Mapped[UUID | None] = mapped_column(_ID, ForeignKey("pro_members.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    send_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    tries: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    used_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    link_id: Mapped[UUID | None] = mapped_column(_ID, ForeignKey("secure_links.id"), nullable=True)


class ProSessionRow(Base):
    __tablename__ = "pro_sessions"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    member_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("pro_members.id"), nullable=False)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    directory_key: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class ProSignRequestRow(Base):
    __tablename__ = "pro_sign_requests"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    doctor_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    paper_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    document_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    sent_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    decided_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    signed_by_member: Mapped[UUID | None] = mapped_column(
        _ID, ForeignKey("pro_members.id"), nullable=True
    )
    signed_document_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    work_item_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ProShareRow(Base):
    __tablename__ = "pro_shares"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    place_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    shared_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    shared_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    withdrawn_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    withdrawn_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ProProfileRequestRow(Base):
    __tablename__ = "pro_profile_requests"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    member_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("pro_members.id"), nullable=False)
    doctor_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    values_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    decided_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    work_item_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ProSettingsRow(Base):
    __tablename__ = "pro_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    doctor_document_kinds: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list
    )
    facility_document_kinds: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list
    )
    result_kind: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ProActivityRow(Base):
    __tablename__ = "pro_activity"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    member_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("pro_members.id"), nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    record_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    record_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
