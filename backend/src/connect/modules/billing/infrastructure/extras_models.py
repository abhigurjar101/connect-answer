"""Billing extras' tables in the tenant's own database (tenant migration t_0081): fees and
their rules, code lists, EOB files, receipt files and a claim's clinical answers. Names,
content, drafts and clinical answers are sealed."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, Date, DateTime, Integer, LargeBinary, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = PG_UUID(as_uuid=True)
_TIME = DateTime(timezone=True)


class FeeRulesRow(Base):
    __tablename__ = "billing_fee_rules"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    cancellation: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    late_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    late_basis: Mapped[str] = mapped_column(Text, nullable=False, default="flat")
    late_amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    late_percent: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    late_after_days: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    late_min_balance_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=100)
    late_repeat_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    late_max_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    late_code: Mapped[str] = mapped_column(Text, nullable=False, default="LATEFEE")
    penalty_code: Mapped[str] = mapped_column(Text, nullable=False, default="PENALTY")
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class FeeRow(Base):
    __tablename__ = "billing_fees"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    key: Mapped[str] = mapped_column(Text, nullable=False)
    charge_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    invoice_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    waived_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    waived_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    waive_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class AdjustmentCodeRow(Base):
    __tablename__ = "billing_adjustment_codes"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    code: Mapped[str] = mapped_column(Text, primary_key=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    # How a posting code posts (t_0086, the old Transaction Code Setup).
    group_code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    payment_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    allowed_cas: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    default_reason: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class EobFileRow(Base):
    __tablename__ = "billing_eob_files"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    content_type: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    draft_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    remittance_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    posted_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class EobContentRow(Base):
    __tablename__ = "billing_eob_content"

    file_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)


class ReceiptFileRow(Base):
    __tablename__ = "billing_receipt_files"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    record_kind: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    content_type: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    removed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    removed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    remove_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class ReceiptContentRow(Base):
    __tablename__ = "billing_receipt_content"

    file_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)


class ClaimClinicalRow(Base):
    __tablename__ = "billing_claim_clinical"

    claim_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
