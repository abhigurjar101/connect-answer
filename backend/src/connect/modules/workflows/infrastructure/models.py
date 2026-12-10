"""Workflow tables. They live in the tenant's own database (t_0030).

A definition keeps its stages and moves as JSON: a version is written whole and an
approved one never changes. An instance names its record by type and id; no database key
points into another module's tables, and none of theirs points here.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, DateTime, Identity, Integer, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class DefinitionRow(Base):
    __tablename__ = "workflows_definitions"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    owner: Mapped[str] = mapped_column(Text, nullable=False)
    record_type: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    stages: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    moves: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_by: Mapped[str] = mapped_column(Text, nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    approved_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    retired_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    retire_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class DefinitionHistoryRow(Base):
    """One change to a definition. Only ever added."""

    __tablename__ = "workflows_definition_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    definition_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    # Filled by the database, so two lines written in the same instant keep their order.
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_employee: Mapped[str] = mapped_column(Text, nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")


class InstanceRow(Base):
    __tablename__ = "workflows_instances"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    definition_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    definition_version: Mapped[int] = mapped_column(Integer, nullable=False)
    owner: Mapped[str] = mapped_column(Text, nullable=False)
    record_type: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    stage: Mapped[str] = mapped_column(Text, nullable=False)
    entered_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    frozen: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    frozen_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    frozen_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    frozen_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class InstanceHistoryRow(Base):
    """One start, move, freeze or unfreeze of an instance. Only ever added."""

    __tablename__ = "workflows_instance_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    instance_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    from_stage: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_stage: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_employee: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class StageRuleRow(Base):
    """A message to prepare when a record enters a stage (t_0082)."""

    __tablename__ = "workflows_stage_rules"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    record_type: Mapped[str] = mapped_column(Text, nullable=False)
    stage: Mapped[str] = mapped_column(Text, nullable=False)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    send_automatically: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    automatic_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID] = mapped_column(_ID, nullable=False)


class StageRuleHistoryRow(Base):
    __tablename__ = "workflows_stage_rule_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    rule_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    by_user: Mapped[UUID] = mapped_column(_ID, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")


class StageMessageRow(Base):
    __tablename__ = "workflows_stage_messages"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    rule_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    instance_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    record_type: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    from_stage: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_stage: Mapped[str] = mapped_column(Text, nullable=False)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    automatic: Mapped[bool] = mapped_column(Boolean, nullable=False)
    prepared_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    decided_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    problem: Mapped[str] = mapped_column(Text, nullable=False, default="")
    message_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class InstanceProblemRow(Base):
    """Something a running workflow could not do on its own. Only ever added."""

    __tablename__ = "workflows_instance_problems"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    instance_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False)
