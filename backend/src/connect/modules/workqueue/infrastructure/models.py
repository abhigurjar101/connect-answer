"""Work queue tables. They live in the tenant's own database.

Until wave 1, step 9 the notes were Intake's `intake_notes`, the "Needs you" items Intake's
`intake_items` and the seen marks Intake's `intake_inbox_seen` (t_0026 renamed them). Their
sealed values are still bound to where they were first written ("intake_notes",
"intake_items"), so rows written before the move open unchanged. Each row names its record
as a type and an id, with no foreign key: no module's table points into another's.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, LargeBinary, Text, Uuid
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class WorkNoteRow(Base):
    __tablename__ = "workqueue_notes"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    record_type: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    severity: Mapped[str] = mapped_column(Text, nullable=False, default="")
    text_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    assigned_to: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    needed_by: Mapped[str] = mapped_column(Text, nullable=False, default="")
    pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    closed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class WorkItemRow(Base):
    __tablename__ = "workqueue_items"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    record_type: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    raised_by: Mapped[str] = mapped_column(Text, nullable=False)
    raised_by_module: Mapped[str] = mapped_column(Text, nullable=False)
    step: Mapped[str] = mapped_column(Text, nullable=False, default="")
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    severity: Mapped[str] = mapped_column(Text, nullable=False, default="normal")
    details_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    assigned_to: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    opened_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    closed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    resolution: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    actions: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    assigned_role: Mapped[str] = mapped_column(Text, nullable=False, default="")
    assigned_team_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    on_expiry: Mapped[str] = mapped_column(Text, nullable=False, default="escalate")
    expired_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    response: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    bucket: Mapped[str] = mapped_column(Text, nullable=False, default="")


class WorkTaskRow(Base):
    __tablename__ = "workqueue_tasks"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    record_type: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    assigned_to: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    due_on: Mapped[str] = mapped_column(Text, nullable=False, default="")
    priority: Mapped[str] = mapped_column(Text, nullable=False, default="normal")
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    done_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    done_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    assigned_team_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    bucket: Mapped[str] = mapped_column(Text, nullable=False, default="")


class WorkTaskEventRow(Base):
    """One line of a task's history. Only ever added."""

    __tablename__ = "workqueue_task_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    task_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    from_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    assigned_to: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class WorkSeenRow(Base):
    """A key already seen: an attachment taken from a mailbox, or an item a person saw."""

    __tablename__ = "workqueue_seen"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    record_type: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    seen_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    seen_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
