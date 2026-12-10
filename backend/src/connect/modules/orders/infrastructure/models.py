"""Orders tables. They live in the tenant's own database.

Until wave 1, step 8 the orders were Intake's `intake_orders` (t_0025 renamed it), with
their items as a list inside the row. Each item is now an `orders_items` row. The sealed
medical part is still bound to where it was first written ("intake_orders"), so orders
sealed before the move open unchanged. An order keeps its contact's id without a foreign
key, and Intake's cases keep the order's id without one: no module's table points into
another's.
"""

from datetime import date, datetime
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
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class OrderRow(Base):
    __tablename__ = "orders_orders"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    order_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    order_date: Mapped[str] = mapped_column(Text, nullable=False, default="")
    needed_date: Mapped[str] = mapped_column(Text, nullable=False, default="")
    self_pay: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    prescriber_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    prescriber_npi: Mapped[str] = mapped_column(Text, nullable=False, default="")
    external_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    medical_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    """The medical part, sealed. None on an order saved before Intake sealed it; that one
    keeps its diagnoses and notes in `items_before_seal` and its details in
    `details_before_seal`."""
    items_before_seal: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    details_before_seal: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    status_changed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    # t_0069: who works it, what it does, what it was made from, and its approval.
    assignee_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    purpose: Mapped[str] = mapped_column(Text, nullable=False, default="delivery")
    from_order_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    made_from: Mapped[str] = mapped_column(Text, nullable=False, default="")
    split_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    approval: Mapped[str] = mapped_column(Text, nullable=False, default="")
    approval_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    approval_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    approval_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # t_0079: who answers for it, the warehouse that fills it, and a draft's soft delete.
    owner_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    warehouse_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    deleted_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    delete_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # t_0102 (wave 3): referring provider, primary care provider, the payer contract.
    referring_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    referring_npi: Mapped[str] = mapped_column(Text, nullable=False, default="")
    pcp_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    pcp_npi: Mapped[str] = mapped_column(Text, nullable=False, default="")
    contract_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class OrderItemRow(Base):
    __tablename__ = "orders_items"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    charge_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    authorization_required: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    price_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    modifiers: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class StatusMoveRow(Base):
    """One status move. Only ever added."""

    __tablename__ = "orders_status_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    from_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_status: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class CheckSettingsRow(Base):
    __tablename__ = "orders_check_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    order_type: Mapped[str] = mapped_column(Text, primary_key=True)
    status: Mapped[str] = mapped_column(Text, primary_key=True)
    checks: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class OrderCounterRow(Base):
    __tablename__ = "orders_counters"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    value: Mapped[int] = mapped_column(BigInteger, nullable=False)


class PaperRow(Base):
    """One paper an order needs. Its document is kept by `documents` and the person asked
    by `directory`, each by id with no key."""

    __tablename__ = "orders_paperwork"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    item_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    requested_from: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    requested_how: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    reask_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_reask_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    document_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    received_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    signed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    valid_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    length_of_need_months: Mapped[int | None] = mapped_column(Integer, nullable=True)
    replaces_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    replaced_by_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    rejected_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    warned_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class PaperMoveRow(Base):
    """One change to a paper. Only ever added."""

    __tablename__ = "orders_paperwork_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    paper_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    from_state: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_state: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    # Filled by the database, so two lines written in the same instant keep their order.
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")


class TypeSettingsRow(Base):
    """Settings per order type that are not checks: whether its orders need an approval."""

    __tablename__ = "orders_type_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    order_type: Mapped[str] = mapped_column(Text, primary_key=True)
    approval_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class FormTemplateRow(Base):
    """A client's wording for one kind of order form, per order type (empty: every type)."""

    __tablename__ = "orders_form_templates"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    order_type: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    wording: Mapped[str] = mapped_column(Text, nullable=False)
    required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    signature: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    document_kind: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class OrderFormRow(Base):
    """One form printed from an order. Its PDFs are documents of `documents`, by id with no
    key. The signer's name is sealed."""

    __tablename__ = "orders_forms"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    document_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    printed_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    printed_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    printed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    signed_document_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    signed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    signer_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    signer_relation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    witnessed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    drawn: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    voided_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    voided_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    void_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class OrderPolicyRow(Base):
    """A policy an order bills, at one rank. The policy is `coverage`'s, by id with no key."""

    __tablename__ = "orders_policies"

    order_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    rank: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    policy_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    payer_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    payer_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    plan_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    defaulted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    chosen_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    chosen_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class CompletionRow(Base):
    """What an order billed and charged when it was completed. Only ever added."""

    __tablename__ = "orders_completions"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    completed_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    completed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    self_pay: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    policies: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    lines: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    total_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    delivery_address_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    # Filled by the database, so two completions in the same instant keep their order.
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)


class PaperworkSettingsRow(Base):
    __tablename__ = "orders_paperwork_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    by_type: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    by_item: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    signed_window_days: Mapped[int] = mapped_column(Integer, nullable=False)
    reask_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    reask_days: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
