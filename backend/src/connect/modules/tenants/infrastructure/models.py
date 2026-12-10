"""Tenant tables."""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    LargeBinary,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base


class TenantRow(Base):
    __tablename__ = "tenants"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    slug: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    healthcare_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    organization_type: Mapped[str] = mapped_column(Text, nullable=False, default="business")
    lifecycle_status: Mapped[str] = mapped_column(Text, nullable=False, default="active")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    go_live_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # The registry (blueprint 16 §3): the key that names the tenant's database, and whether
    # that database is ready. Other registry columns belong to the fleet runner.
    key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="provisioning")


class MembershipRow(Base):
    """A person's role in the organization, in the organization's own database (D30)."""

    __tablename__ = "user_role"
    __table_args__ = (UniqueConstraint("user_id", name="user_role_one_per_person"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    user_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProfileRow(Base):
    __tablename__ = "tenant_profiles"

    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    legal_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Emptied once the value is sealed in tax_id_sealed (D38); read only as a fallback.
    tax_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tax_id_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    npi: Mapped[str] = mapped_column(Text, nullable=False, default="")
    address_line1: Mapped[str] = mapped_column(Text, nullable=False, default="")
    address_line2: Mapped[str] = mapped_column(Text, nullable=False, default="")
    city: Mapped[str] = mapped_column(Text, nullable=False, default="")
    state: Mapped[str] = mapped_column(Text, nullable=False, default="")
    postal_code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    go_live_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    # How to reach the company (t_0086).
    phone: Mapped[str] = mapped_column(Text, nullable=False, default="")
    fax: Mapped[str] = mapped_column(Text, nullable=False, default="")
    email: Mapped[str] = mapped_column(Text, nullable=False, default="")


class BranchRow(Base):
    __tablename__ = "tenant_branches"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    address_line1: Mapped[str] = mapped_column(Text, nullable=False, default="")
    address_line2: Mapped[str] = mapped_column(Text, nullable=False, default="")
    city: Mapped[str] = mapped_column(Text, nullable=False, default="")
    state: Mapped[str] = mapped_column(Text, nullable=False, default="")
    postal_code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    phone: Mapped[str] = mapped_column(Text, nullable=False, default="")
    npi: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # The billing identity (t_0019). The tax id is only ever stored sealed.
    tax_id_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    ptan: Mapped[str] = mapped_column(Text, nullable=False, default="")
    taxonomy_code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    time_zone: Mapped[str] = mapped_column(Text, nullable=False, default="")
    default_billing: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The old page's plainer values and the sealed bank account (t_0086).
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    bank_account_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    # The parent branch for roll-up reports, and the days it applies (t_0091).
    parent_branch_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    parent_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    parent_until: Mapped[date | None] = mapped_column(Date, nullable=True)


class InvitationRow(Base):
    """An invitation to join the organization, in the organization's own database."""

    __tablename__ = "tenant_invitation"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    token_hash: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True)
    invited_by: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OnboardingSkipRow(Base):
    __tablename__ = "tenant_onboarding_skips"

    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    section: Mapped[str] = mapped_column(Text, primary_key=True)
    skipped_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
