"""Tables for organizing work (t_0082): note comments, reasons per note type, buckets,
settings, queues, shifts, the record of hand-outs and task reminders."""

from datetime import datetime, time
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Integer, LargeBinary, SmallInteger, Text, Time, Uuid
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class NoteCommentRow(Base):
    __tablename__ = "workqueue_note_comments"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    note_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    text_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class ReasonLinkRow(Base):
    __tablename__ = "workqueue_note_reason_links"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    note_type: Mapped[str] = mapped_column(Text, primary_key=True)
    reasons: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)


class PersonBucketsRow(Base):
    __tablename__ = "workqueue_person_buckets"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    user_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    buckets: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    updated_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class WorkSettingsRow(Base):
    __tablename__ = "workqueue_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    enforce_buckets: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reminders_on: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    remind_hours_before: Mapped[int] = mapped_column(Integer, nullable=False, default=24)
    email_reminders: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class QueueRow(Base):
    __tablename__ = "workqueue_queues"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    key: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    rule: Mapped[str] = mapped_column(Text, nullable=False)
    manager_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class ShiftRow(Base):
    __tablename__ = "workqueue_queue_shifts"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    queue_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    days: Mapped[list[int]] = mapped_column(ARRAY(SmallInteger), nullable=False)
    starts: Mapped[time] = mapped_column(Time, nullable=False)
    ends: Mapped[time] = mapped_column(Time, nullable=False)
    time_zone: Mapped[str] = mapped_column(Text, nullable=False)
    branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    members: Mapped[list[UUID]] = mapped_column(ARRAY(_ID), nullable=False, default=list)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class AssignmentRow(Base):
    __tablename__ = "workqueue_assignments"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    queue_key: Mapped[str] = mapped_column(Text, nullable=False)
    target_type: Mapped[str] = mapped_column(Text, nullable=False)
    target_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    assigned_to: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    rule: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ReminderRow(Base):
    __tablename__ = "workqueue_reminders"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    task_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    user_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    due_on: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    snoozed_until: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
