"""Tables of Intake's referral and document options (t_0101). No patient data."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Integer, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class IntakeOptionsRow(Base):
    __tablename__ = "intake_options"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class IntakeFaxFlagsRow(Base):
    __tablename__ = "intake_fax_flags"

    fax_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    urgent: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class IntakeReceiptRow(Base):
    __tablename__ = "intake_receipts"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    fax_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    to_number: Mapped[str] = mapped_column(Text, nullable=False)
    words: Mapped[str] = mapped_column(Text, nullable=False)
    reference: Mapped[str] = mapped_column(Text, nullable=False)
    sender_label: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    decided_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    sent_reference: Mapped[str] = mapped_column(Text, nullable=False)
    problem: Mapped[str] = mapped_column(Text, nullable=False)


class IntakeRetentionRunRow(Base):
    __tablename__ = "intake_retention_runs"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    faxes: Mapped[int] = mapped_column(Integer, nullable=False)
    orders: Mapped[int] = mapped_column(Integer, nullable=False)
    fax_days: Mapped[int] = mapped_column(Integer, nullable=False)
    case_days: Mapped[int] = mapped_column(Integer, nullable=False)


class IntakeRetentionItemRow(Base):
    __tablename__ = "intake_retention_items"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    item_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    run_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    deleted_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
