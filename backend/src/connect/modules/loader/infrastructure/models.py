"""Loader tables. They live in the tenant's own database (t_0044).

An entry names the record it made by id, with no foreign key into another module's table.
No row's values are kept: only keyed fingerprints, the problems' words and the counts.
"""

from datetime import datetime
from typing import Any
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
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class RunRow(Base):
    __tablename__ = "loader_runs"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    folder: Mapped[str] = mapped_column(Text, nullable=False)
    source_system: Mapped[str] = mapped_column(Text, nullable=False, default="")
    manifest_sha256: Mapped[str] = mapped_column(Text, nullable=False, default="")
    counts: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    problem_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    run_by: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class ProblemRow(Base):
    __tablename__ = "loader_problems"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    run_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("loader_runs.id"), nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    field: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reason: Mapped[str] = mapped_column(Text, nullable=False)


class EntryRow(Base):
    __tablename__ = "loader_entries"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    legacy_id: Mapped[str] = mapped_column(Text, primary_key=True)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    row_hash: Mapped[str] = mapped_column(Text, nullable=False)
    record_stamp: Mapped[str] = mapped_column(Text, nullable=False)
    run_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("loader_runs.id"), nullable=False)
    loaded_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class BatchModel(Base):
    """A staged batch (t_0082). No row values: those are sealed in `loader_batch_rows`."""

    __tablename__ = "loader_batches"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    file_name: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    source_bucket: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_key: Mapped[str] = mapped_column(Text, nullable=False, default="")
    header: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    mapping: Mapped[dict[str, str]] = mapped_column(JSONB, nullable=False)
    dropped: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    error_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    file_problems: Mapped[list[dict[str, str]]] = mapped_column(JSONB, nullable=False)
    estimate: Mapped[dict[str, int]] = mapped_column(JSONB, nullable=False)
    loaded_counts: Mapped[dict[str, int]] = mapped_column(JSONB, nullable=False)
    reconciled_counts: Mapped[dict[str, int]] = mapped_column(JSONB, nullable=False)
    validated_run_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    load_run_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reconcile_run_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    keep_until: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    cleared_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    cleared_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    job: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    job_state: Mapped[str] = mapped_column(Text, nullable=False, default="idle")
    job_heartbeat_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    job_phase: Mapped[str] = mapped_column(Text, nullable=False, default="")
    job_done: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    job_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class BatchRowModel(Base):
    """A staged row: its values sealed with the organization's key, its problems in words."""

    __tablename__ = "loader_batch_rows"

    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    batch_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("loader_batches.id"), primary_key=True)
    line: Mapped[int] = mapped_column(Integer, primary_key=True)
    cells: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    problems: Mapped[list[dict[str, str]]] = mapped_column(JSONB, nullable=False)
    has_problems: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    edited: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class SavedMappingModel(Base):
    """A saved column mapping, in the platform database (pl_0008). Names only."""

    __tablename__ = "loader_saved_mappings"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    mapping: Mapped[dict[str, str]] = mapped_column(JSONB, nullable=False)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
