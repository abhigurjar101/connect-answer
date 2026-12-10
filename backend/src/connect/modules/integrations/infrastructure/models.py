"""Integrations tables. They live in the tenant's own database (t_0043).

A message names the records it made by id, with no foreign key into another module's
table. Payloads are sealed. History and field maps are only ever added.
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


class ConnectionRow(Base):
    __tablename__ = "integrations_connections"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    direction: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    adapter: Mapped[str] = mapped_column(Text, nullable=False)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    secret_ref: Mapped[str] = mapped_column(Text, nullable=False, default="")
    subscriptions: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    match_on: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    cursor: Mapped[str] = mapped_column(Text, nullable=False, default="")
    received_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="person")
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class FieldMapRow(Base):
    __tablename__ = "integrations_field_maps"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    connection_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("integrations_connections.id"))
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    rules: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class InboundRow(Base):
    __tablename__ = "integrations_inbound"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    connection_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("integrations_connections.id"))
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    external_id: Mapped[str] = mapped_column(Text, nullable=False)
    payload_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    status_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    map_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records: Mapped[dict[str, str]] = mapped_column(JSONB, nullable=False)
    resolved_contact_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    create_contact: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    work_item_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sent_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    received_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    ack_code: Mapped[str] = mapped_column(Text, nullable=False, default="")


class OutboundRow(Base):
    __tablename__ = "integrations_outbound"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    connection_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("integrations_connections.id"))
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    external_id: Mapped[str] = mapped_column(Text, nullable=False)
    payload_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    status_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    record_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    record_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    last_attempt_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    partner_reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sent_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    ack_code: Mapped[str] = mapped_column(Text, nullable=False, default="")


class HistoryRow(Base):
    __tablename__ = "integrations_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    message_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    direction: Mapped[str] = mapped_column(Text, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    from_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_status: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class LinkRow(Base):
    __tablename__ = "integrations_links"

    connection_id: Mapped[UUID] = mapped_column(
        _ID, ForeignKey("integrations_connections.id"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    external_id: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class ResultRow(Base):
    """A result for a contact (t_0079). What it says is sealed."""

    __tablename__ = "integrations_results"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    connection_id: Mapped[UUID | None] = mapped_column(
        _ID, ForeignKey("integrations_connections.id"), nullable=True
    )
    inbound_id: Mapped[UUID | None] = mapped_column(
        _ID, ForeignKey("integrations_inbound.id"), nullable=True
    )
    replaces_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    reported_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    body_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class AckRow(Base):
    """An HL7 acknowledgement sent or received (t_0079). The text is sealed."""

    __tablename__ = "integrations_acks"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    connection_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("integrations_connections.id"))
    direction: Mapped[str] = mapped_column(Text, nullable=False)
    message_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    control_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    raw_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class EmrSettingsRow(Base):
    """A client's choices for one order system (t_0113)."""

    __tablename__ = "integrations_emr_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    system: Mapped[str] = mapped_column(Text, primary_key=True)
    enabled: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    field_map: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class EmrOperationRow(Base):
    """One attempt at an order-system operation (t_0113). No patient data."""

    __tablename__ = "integrations_emr_operations"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    system: Mapped[str] = mapped_column(Text, nullable=False)
    operation: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    record_type: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    external_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    patient_external_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    already: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    problem: Mapped[str] = mapped_column(Text, nullable=False, default="")
    work_item_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    started_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class EmrLinkRow(Base):
    """The id an order system gave one of our records (t_0113)."""

    __tablename__ = "integrations_emr_links"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    system: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    record_type: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    external_id: Mapped[str] = mapped_column(Text, nullable=False)
    patient_external_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    operation_id: Mapped[UUID | None] = mapped_column(
        _ID, ForeignKey("integrations_emr_operations.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
