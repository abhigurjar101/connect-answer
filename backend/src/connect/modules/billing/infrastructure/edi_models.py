"""Billing tables for claim files, the clearinghouse setup, payers' status answers, billing
options and reopened deposits (tenant migration t_0080). A file's content is sealed and
never changes; status answers and reopenings are only added."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, LargeBinary, Text, Uuid
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class EdiSetupRow(Base):
    __tablename__ = "billing_edi_setup"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    clearinghouse: Mapped[str] = mapped_column(Text, nullable=False, default="")
    submitter_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    submitter_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    contact_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    contact_phone: Mapped[str] = mapped_column(Text, nullable=False, default="")
    receiver_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    receiver_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    usage: Mapped[str] = mapped_column(Text, nullable=False, default="production")
    status_requests: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status_after_days: Mapped[int] = mapped_column(Integer, nullable=False, default=21)
    validate_before_sending: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class EdiFileRow(Base):
    __tablename__ = "billing_edi_files"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    direction: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    content_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    clearinghouse: Mapped[str] = mapped_column(Text, nullable=False, default="")
    batch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    claim_ids: Mapped[list[UUID]] = mapped_column(ARRAY(_ID), nullable=False, default=list)
    control_number: Mapped[str] = mapped_column(Text, nullable=False, default="")
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    processed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    uploaded_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    uploaded_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ClaimStatusRow(Base):
    __tablename__ = "billing_claim_statuses"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    claim_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False)
    status_code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    payer_claim_number: Mapped[str] = mapped_column(Text, nullable=False, default="")
    paid_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")


class BillingOptionsRow(Base):
    __tablename__ = "billing_options"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    deposit_reopen: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    default_modifier: Mapped[str] = mapped_column(Text, nullable=False, default="")
    release_clean_claims: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    deductible_unknown: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    proof_before_claim: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    route_enforced: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    switches_updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    switches_updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class DepositReopeningRow(Base):
    __tablename__ = "billing_deposit_reopenings"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    deposit_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    by_user: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
