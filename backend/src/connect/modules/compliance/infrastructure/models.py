"""Compliance tables. They live in the tenant's own database (t_0039).

A device names its contact and order by id, with no foreign key into another module's
table. The serial and the device maker's references are sealed. Usage is one row per
device and day.
"""

from datetime import date, datetime
from decimal import Decimal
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
    Numeric,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class DeviceRow(Base):
    __tablename__ = "compliance_devices"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    item_code: Mapped[str] = mapped_column(Text, nullable=False)
    branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    setup_on: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    status_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    serial_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    patient_reference_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    device_reference_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    has_device_reference: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    fetched_through: Mapped[date | None] = mapped_column(Date, nullable=True)
    met_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    alerted_status: Mapped[str] = mapped_column(Text, nullable=False, default="")
    coached_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    maker: Mapped[str] = mapped_column(Text, nullable=False, default="")
    trial: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    first_trial_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    removed_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    removed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    enrolled_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    met_order_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    long_term_since: Mapped[date | None] = mapped_column(Date, nullable=True)
    next_check_on: Mapped[date | None] = mapped_column(Date, nullable=True)


class UsageRow(Base):
    __tablename__ = "compliance_usage"

    device_id: Mapped[UUID] = mapped_column(
        _ID, ForeignKey("compliance_devices.id"), primary_key=True
    )
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    received_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class WindowRow(Base):
    __tablename__ = "compliance_windows"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    device_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("compliance_devices.id"))
    evaluated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    result: Mapped[str] = mapped_column(Text, nullable=False)
    window_start: Mapped[date] = mapped_column(Date, nullable=False)
    window_end: Mapped[date] = mapped_column(Date, nullable=False)
    days_required: Mapped[int] = mapped_column(Integer, nullable=False)
    days_met: Mapped[int] = mapped_column(Integer, nullable=False)
    rule_set_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class DeviceMoveRow(Base):
    __tablename__ = "compliance_device_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    device_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("compliance_devices.id"))
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    from_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_status: Mapped[str] = mapped_column(Text, nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class SettingsRow(Base):
    __tablename__ = "compliance_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    coaching: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    alerts: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    follow_up_days: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    order_when_met: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    met_order_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    met_order_codes: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    long_term: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    long_term_every_days: Mapped[int] = mapped_column(Integer, nullable=False, default=90)
    long_term_orders: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    report_every_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class NoteRow(Base):
    __tablename__ = "compliance_notes"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    device_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("compliance_devices.id"))
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    closed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class FollowUpRow(Base):
    __tablename__ = "compliance_follow_ups"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    device_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("compliance_devices.id"))
    due_on: Mapped[date] = mapped_column(Date, nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    bucket: Mapped[str] = mapped_column(Text, nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    assignee_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    done_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    done_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    done_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    raised_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class ReportRow(Base):
    __tablename__ = "compliance_reports"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    device_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("compliance_devices.id"))
    document_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    period_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    read_status: Mapped[str] = mapped_column(Text, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_try_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    problem: Mapped[str] = mapped_column(Text, nullable=False, default="")
    proposed: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    decided_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    decided_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    decision_note: Mapped[str] = mapped_column(Text, nullable=False, default="")


class TherapyRow(Base):
    __tablename__ = "compliance_therapy"

    device_id: Mapped[UUID] = mapped_column(
        _ID, ForeignKey("compliance_devices.id"), primary_key=True
    )
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    ahi: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    leak_median: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    leak_95: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    pressure_median: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    pressure_95: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    pressure_max: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    hourly: Mapped[list[int]] = mapped_column(ARRAY(Integer), nullable=False, default=list)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    received_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    central_ai: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    obstructive_ai: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    unknown_ai: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    rera_index: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)


class LongTermCheckRow(Base):
    __tablename__ = "compliance_long_term_checks"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    device_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("compliance_devices.id"))
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    checked_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    result: Mapped[str] = mapped_column(Text, nullable=False)
    days_known: Mapped[int] = mapped_column(Integer, nullable=False)
    days_counting: Mapped[int] = mapped_column(Integer, nullable=False)
    days_required: Mapped[int] = mapped_column(Integer, nullable=False)
    min_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    rule_set_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    order_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
