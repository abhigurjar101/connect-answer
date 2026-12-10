"""Resupply tables. They live in the tenant's own database (t_0038).

An enrolment and a cycle name their contact and order by id, with no foreign key into
another module's table. A cycle's new address and insurance note are sealed. The database
holds one live cycle per enrolment and an order only after a recorded confirmation.
"""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    LargeBinary,
    SmallInteger,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class ProgramRow(Base):
    __tablename__ = "resupply_programs"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    order_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    lead_days: Mapped[int] = mapped_column(Integer, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    attempt_gap_days: Mapped[int] = mapped_column(Integer, nullable=False)
    not_now_days: Mapped[int] = mapped_column(Integer, nullable=False)
    requires_policy: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class ProgramItemRow(Base):
    __tablename__ = "resupply_program_items"

    program_id: Mapped[UUID] = mapped_column(
        _ID, ForeignKey("resupply_programs.id"), primary_key=True
    )
    code: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    every_days: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    max_quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    bundle: Mapped[str] = mapped_column(Text, nullable=False, default="")
    role: Mapped[str] = mapped_column(Text, nullable=False, default="")


class EnrolmentRow(Base):
    __tablename__ = "resupply_enrolments"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    program_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("resupply_programs.id"))
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    status_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    started_on: Mapped[date] = mapped_column(Date, nullable=False)
    next_due_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class EnrolmentItemRow(Base):
    __tablename__ = "resupply_enrolment_items"

    enrolment_id: Mapped[UUID] = mapped_column(
        _ID, ForeignKey("resupply_enrolments.id"), primary_key=True
    )
    code: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    not_before: Mapped[date | None] = mapped_column(Date, nullable=True)


class EnrolmentMoveRow(Base):
    __tablename__ = "resupply_enrolment_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    enrolment_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("resupply_enrolments.id"))
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    from_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_status: Mapped[str] = mapped_column(Text, nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class CycleRow(Base):
    __tablename__ = "resupply_cycles"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    enrolment_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("resupply_enrolments.id"))
    program_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("resupply_programs.id"))
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    due_on: Mapped[date] = mapped_column(Date, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_attempt_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    escalated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    confirmed_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    confirmed_by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    confirmed_reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    address_changed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    new_address_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    insurance_changed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    insurance_note_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    order_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    next_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    outcome_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    review_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    owner_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    assignee_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    order_detail: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class CycleItemRow(Base):
    __tablename__ = "resupply_cycle_items"

    cycle_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("resupply_cycles.id"), primary_key=True)
    code: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    eligible_on: Mapped[date] = mapped_column(Date, nullable=False)
    due_on: Mapped[date] = mapped_column(Date, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    max_quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    confirmed_quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    product: Mapped[str] = mapped_column(Text, nullable=False, default="")


class PrimaryRow(Base):
    """The contact's current mask or tubing on one enrolment (t_0078)."""

    __tablename__ = "resupply_enrolment_primary"

    enrolment_id: Mapped[UUID] = mapped_column(
        _ID, ForeignKey("resupply_enrolments.id"), primary_key=True
    )
    role: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    product: Mapped[str] = mapped_column(Text, nullable=False, default="")
    size: Mapped[str] = mapped_column(Text, nullable=False, default="")
    set_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    set_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class PrimaryChangeRow(Base):
    __tablename__ = "resupply_enrolment_primary_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    enrolment_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("resupply_enrolments.id"))
    role: Mapped[str] = mapped_column(Text, nullable=False)
    from_code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    from_product: Mapped[str] = mapped_column(Text, nullable=False, default="")
    from_size: Mapped[str] = mapped_column(Text, nullable=False, default="")
    to_code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    to_product: Mapped[str] = mapped_column(Text, nullable=False, default="")
    to_size: Mapped[str] = mapped_column(Text, nullable=False, default="")
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class CycleMoveRow(Base):
    __tablename__ = "resupply_cycle_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    cycle_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("resupply_cycles.id"))
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    from_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_status: Mapped[str] = mapped_column(Text, nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
