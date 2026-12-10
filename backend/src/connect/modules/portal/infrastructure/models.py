"""Portal tables. They live in the tenant's own database (t_0074). A contact is named by
id, with no foreign key into another module's table. Phones, emails and caller addresses
are kept only as keyed fingerprints; a request's values are sealed."""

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


class SecureLinkRow(Base):
    __tablename__ = "secure_links"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    record_type: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    single_use: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    opened_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    open_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    used_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    withdrawn_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    withdrawn_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class PortalSettingsRow(Base):
    __tablename__ = "portal_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    everyone: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    document_kinds: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    pay_minimum_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    pay_fee_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pay_fee_basis_points: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class PortalAccessRow(Base):
    __tablename__ = "portal_access"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    contact_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    changed_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    changed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class PortalAccountRow(Base):
    __tablename__ = "portal_accounts"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    address_kind: Mapped[str] = mapped_column(Text, nullable=False)
    address_lookup: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    last_sign_in_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class PortalChallengeRow(Base):
    __tablename__ = "portal_challenges"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    address_kind: Mapped[str] = mapped_column(Text, nullable=False)
    address_lookup: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    code_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    contact_ids: Mapped[list[UUID]] = mapped_column(ARRAY(_ID), nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    send_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    tries: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    used_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    link_id: Mapped[UUID | None] = mapped_column(_ID, ForeignKey("secure_links.id"), nullable=True)


class PortalSessionRow(Base):
    __tablename__ = "portal_sessions"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    account_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("portal_accounts.id"), nullable=False)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    contact_ids: Mapped[list[UUID]] = mapped_column(ARRAY(_ID), nullable=False)
    contact_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class PortalSignInEventRow(Base):
    __tablename__ = "portal_sign_in_events"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    address_lookup: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    caller_lookup: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class PortalChangeRequestRow(Base):
    __tablename__ = "portal_change_requests"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    values_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    account_id: Mapped[UUID | None] = mapped_column(
        _ID, ForeignKey("portal_accounts.id"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    decided_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    work_item_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
