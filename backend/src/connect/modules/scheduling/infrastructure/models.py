"""Scheduling tables. They live in the tenant's own database.

Until wave 3, step 1 the appointments were Intake's `intake_appointments` (t_0031 renamed
them). An address Intake sealed is still bound to "intake_appointments", so rows written
before the move open unchanged. Each appointment names its record as a type and an id,
with no foreign key into another module's table. The exclusion constraint
`scheduling_appointments_no_double_booking` refuses two holds on one seat of a resource at
overlapping times.
"""

from datetime import date, datetime, time
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Identity,
    Integer,
    LargeBinary,
    SmallInteger,
    Text,
    Time,
    Uuid,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class ResourceRow(Base):
    __tablename__ = "scheduling_resources"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    user_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    feed_ref: Mapped[str] = mapped_column(Text, nullable=False, default="")
    vehicle_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class HoursRow(Base):
    __tablename__ = "scheduling_hours"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    owner_kind: Mapped[str] = mapped_column(Text, nullable=False)
    owner_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    weekday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    starts: Mapped[time] = mapped_column(Time, nullable=False)
    ends: Mapped[time] = mapped_column(Time, nullable=False)


class BlockRow(Base):
    __tablename__ = "scheduling_blocks"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    resource_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    starts_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    ends_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    removed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    removed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    yearly: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    series_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class TypeRow(Base):
    __tablename__ = "scheduling_types"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    buffer_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    resource_kinds: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class AppointmentRow(Base):
    __tablename__ = "scheduling_appointments"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    record_type: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    contact_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    type_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False, default="")
    branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    resource_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    seat: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    held_until: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    starts_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    ends_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    time_zone: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    reminder: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notify: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    address_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    booked_origin: Mapped[str] = mapped_column(Text, nullable=False)
    booked_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    booked_by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    decided_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    decided_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    rescheduled_from: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    rescheduled_to: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reminder_sent_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    alerted_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class AppointmentMoveRow(Base):
    """One line of an appointment's history. Only ever added."""

    __tablename__ = "scheduling_appointment_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    appointment_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    from_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_status: Mapped[str] = mapped_column(Text, nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class SettingsRow(Base):
    __tablename__ = "scheduling_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    reminder_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=24)
    confirm_alert_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=48)
    send_confirmations: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    order_moves: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class HourRuleRow(Base):
    """A repeating series of working hours. Ended or switched off, never deleted."""

    __tablename__ = "scheduling_hour_rules"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    owner_kind: Mapped[str] = mapped_column(Text, nullable=False)
    owner_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    every_weeks: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1)
    intervals: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    split_from: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class HourExceptionRow(Base):
    """One day with other working hours, or none. Removed, never deleted."""

    __tablename__ = "scheduling_hour_exceptions"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    owner_kind: Mapped[str] = mapped_column(Text, nullable=False)
    owner_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    stretches: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class RouteRow(Base):
    """A resource's day of deliveries. Cancelled or finished, never deleted."""

    __tablename__ = "scheduling_routes"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    resource_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="person")
    feed_ref: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    optimized_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class RouteStopRow(Base):
    """One appointment on one route. Taken off, never deleted."""

    __tablename__ = "scheduling_route_stops"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    route_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    appointment_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    transfer_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    leg: Mapped[str | None] = mapped_column(Text, nullable=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    drive_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    arrive_by: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    arrived_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    reason_code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    proof_document_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    photo_document_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class PositionRow(Base):
    """A technician's last position while on a started route: one row per resource, the
    place sealed, forgotten when the route is finished or twelve hours after it was
    reported."""

    __tablename__ = "scheduling_positions"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    resource_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    user_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    route_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    place_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    reported_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class PushDeviceRow(Base):
    """A person's phone that takes push notices (its Expo push token). Forgotten by
    deleting the row: it holds nothing but the token."""

    __tablename__ = "scheduling_push_devices"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    user_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    token: Mapped[str] = mapped_column(Text, nullable=False)
    platform: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
