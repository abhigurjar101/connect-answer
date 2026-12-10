"""Order type setup, CMN links, question sets and Rx drafts (t_0079). They live in the
tenant's own database. A document, a branch, a contact or a directory person is named by id
with no key; an order's device values and an Rx draft's body are sealed."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Integer, LargeBinary, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class OrderTypeRow(Base):
    __tablename__ = "orders_types"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    code: Mapped[str] = mapped_column(Text, primary_key=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    parent_code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    delivery_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    diagnosis_rule: Mapped[str] = mapped_column(Text, nullable=False, default="any")
    packages: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    ship_signature: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    setup: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    """The old screen's setup of the type (t_0086). None: never saved."""
    profile: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    """Urgency, service or equipment, dates and claim route (t_0095). None: never saved."""


class LegacyStatusRow(Base):
    __tablename__ = "orders_legacy_statuses"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    status_key: Mapped[str] = mapped_column(Text, primary_key=True)
    legacy_status: Mapped[str] = mapped_column(Text, nullable=False)
    order_status: Mapped[str] = mapped_column(Text, nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class TypeImportRow(Base):
    __tablename__ = "orders_type_imports"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str] = mapped_column(Text, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="legacy")
    provenance: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    state: Mapped[str] = mapped_column(Text, nullable=False, default="draft")
    result: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    decided_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class TypeLineRow(Base):
    __tablename__ = "orders_type_lines"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_type: Mapped[str] = mapped_column(Text, nullable=False)
    branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    price_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    modifiers: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    setup_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pickup_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    exchange_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vendor_product_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    main: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    paper_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class TypeDiagnosisRow(Base):
    __tablename__ = "orders_type_diagnoses"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    order_type: Mapped[str] = mapped_column(Text, primary_key=True)
    code: Mapped[str] = mapped_column(Text, primary_key=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class TypeTemplateRow(Base):
    __tablename__ = "orders_type_templates"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_type: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    document_kind: Mapped[str] = mapped_column(Text, nullable=False, default="OFRM")
    document_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class TypeMessageRow(Base):
    __tablename__ = "orders_type_messages"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    order_type: Mapped[str] = mapped_column(Text, primary_key=True)
    event: Mapped[str] = mapped_column(Text, primary_key=True)
    template_key: Mapped[str] = mapped_column(Text, nullable=False)
    auto_send: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class TypeCodeRow(Base):
    __tablename__ = "orders_type_codes"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    system: Mapped[str] = mapped_column(Text, primary_key=True)
    outside_code: Mapped[str] = mapped_column(Text, primary_key=True)
    order_type: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class DeviceFieldRow(Base):
    __tablename__ = "orders_device_fields"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_type: Mapped[str] = mapped_column(Text, nullable=False)
    key: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    unit: Mapped[str] = mapped_column(Text, nullable=False, default="")
    choices: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    default_value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    required_on_save: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    required_on_sign: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class DeviceValuesRow(Base):
    """An order's device setting values, sealed, bound to "orders_device_values"."""

    __tablename__ = "orders_device_values"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    order_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    values_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class AutoMoveRow(Base):
    __tablename__ = "orders_auto_moves"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    from_status: Mapped[str] = mapped_column(Text, nullable=False)
    to_status: Mapped[str] = mapped_column(Text, nullable=False)
    checks: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class PaperLinkRow(Base):
    __tablename__ = "orders_paper_links"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    paper_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    item_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    linked_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    linked_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    unlinked_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    unlinked_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class QuestionSetRow(Base):
    __tablename__ = "orders_question_sets"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    paper_kind: Mapped[str] = mapped_column(Text, nullable=False, default="")
    questions: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class RxDraftRow(Base):
    """A draft prescription. Its body is sealed, bound to "orders_rx_drafts"."""

    __tablename__ = "orders_rx_drafts"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    prescriber_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    prescriber_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    prescriber_npi: Mapped[str] = mapped_column(Text, nullable=False, default="")
    body_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    document_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    handed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    closed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    close_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    external_ref: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
