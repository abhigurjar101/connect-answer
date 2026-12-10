"""Payables tables. They live in the tenant's own database (t_0041).

A purchase order line names its inventory item by id, with no foreign key into another
module's table. A vendor's remittance note is sealed; no bank detail has a column.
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
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class VendorRow(Base):
    __tablename__ = "payables_vendors"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    email: Mapped[str] = mapped_column(Text, nullable=False, default="")
    phone: Mapped[str] = mapped_column(Text, nullable=False, default="")
    addresses: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    terms_days: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False)
    tax_form_received: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    remittance_note_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    remittance_secret_ref: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class PoRow(Base):
    __tablename__ = "payables_purchase_orders"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[str] = mapped_column(Text, nullable=False)
    vendor_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("payables_vendors.id"))
    status: Mapped[str] = mapped_column(Text, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False)
    total: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expected_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    approved_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    sent_via: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sent_to: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sent_reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tracking: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    copied_from: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class PoLineRow(Base):
    __tablename__ = "payables_po_lines"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    po_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("payables_purchase_orders.id"))
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    item_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_cost: Mapped[int] = mapped_column(BigInteger, nullable=False)
    received: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    vendor_part_number: Mapped[str] = mapped_column(Text, nullable=False, default="")
    purchase_unit: Mapped[str] = mapped_column(Text, nullable=False, default="")
    units_per: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class VendorItemRow(Base):
    __tablename__ = "payables_vendor_items"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    vendor_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("payables_vendors.id"))
    item_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    vendor_part_number: Mapped[str] = mapped_column(Text, nullable=False, default="")
    unit_cost: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False)
    minimum_order: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    preferred: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    purchase_unit: Mapped[str] = mapped_column(Text, nullable=False, default="")
    units_per_purchase: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ReceiptRow(Base):
    __tablename__ = "payables_receipts"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    po_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("payables_purchase_orders.id"))
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    received_on: Mapped[date] = mapped_column(Date, nullable=False)
    location_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class ReceiptLineRow(Base):
    __tablename__ = "payables_receipt_lines"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    receipt_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("payables_receipts.id"))
    po_line_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("payables_po_lines.id"))
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    lot: Mapped[str] = mapped_column(Text, nullable=False, default="")
    expires_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    serials: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    movement_ids: Mapped[list[UUID]] = mapped_column(ARRAY(_ID), nullable=False, default=list)


class BillRow(Base):
    __tablename__ = "payables_bills"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    vendor_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("payables_vendors.id"))
    invoice_number: Mapped[str] = mapped_column(Text, nullable=False)
    bill_date: Mapped[date] = mapped_column(Date, nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False)
    total: Mapped[int] = mapped_column(BigInteger, nullable=False)
    adjusted: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    po_id: Mapped[UUID | None] = mapped_column(
        _ID, ForeignKey("payables_purchase_orders.id"), nullable=True
    )
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    issues: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    alerted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    scheduled_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    entered_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    approved_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    patient_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    """Whom an outside provider's invoice is for, as typed (t_0087): sealed JSON."""


class BillLineRow(Base):
    __tablename__ = "payables_bill_lines"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    bill_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("payables_bills.id"))
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    po_line_id: Mapped[UUID | None] = mapped_column(
        _ID, ForeignKey("payables_po_lines.id"), nullable=True
    )
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_cost: Mapped[int] = mapped_column(BigInteger, nullable=False)
    modifiers: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)


class PaymentRow(Base):
    __tablename__ = "payables_payments"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    vendor_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("payables_vendors.id"))
    paid_on: Mapped[date] = mapped_column(Date, nullable=False)
    method: Mapped[str] = mapped_column(Text, nullable=False)
    reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    currency: Mapped[str] = mapped_column(Text, nullable=False)
    total: Mapped[int] = mapped_column(BigInteger, nullable=False)
    comments: Mapped[str] = mapped_column(Text, nullable=False, default="")
    recorded_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    voided_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    void_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class PaymentLineRow(Base):
    __tablename__ = "payables_payment_lines"

    payment_id: Mapped[UUID] = mapped_column(
        _ID, ForeignKey("payables_payments.id"), primary_key=True
    )
    bill_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("payables_bills.id"), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    amount: Mapped[int] = mapped_column(BigInteger, nullable=False)


class CreditRow(Base):
    __tablename__ = "payables_credits"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    vendor_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("payables_vendors.id"))
    number: Mapped[str] = mapped_column(Text, nullable=False)
    credit_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False)
    amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    recorded_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class LedgerRowModel(Base):
    __tablename__ = "payables_ledger"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    posting_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    vendor_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("payables_vendors.id"))
    amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False)
    bill_id: Mapped[UUID | None] = mapped_column(
        _ID, ForeignKey("payables_bills.id"), nullable=True
    )
    payment_id: Mapped[UUID | None] = mapped_column(
        _ID, ForeignKey("payables_payments.id"), nullable=True
    )
    credit_id: Mapped[UUID | None] = mapped_column(
        _ID, ForeignKey("payables_credits.id"), nullable=True
    )
    reverses_id: Mapped[UUID | None] = mapped_column(
        _ID, ForeignKey("payables_ledger.id"), nullable=True
    )
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class HistoryRow(Base):
    __tablename__ = "payables_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    record_kind: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    from_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_status: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class CounterRow(Base):
    __tablename__ = "payables_counters"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    series: Mapped[str] = mapped_column(Text, primary_key=True)
    next_value: Mapped[int] = mapped_column(BigInteger, nullable=False)


class SettingsRow(Base):
    __tablename__ = "payables_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    currency: Mapped[str] = mapped_column(Text, nullable=False)
    approval_limits: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    same_person_limit: Mapped[int] = mapped_column(BigInteger, nullable=False)
    quantity_tolerance_percent: Mapped[int] = mapped_column(Integer, nullable=False)
    price_tolerance_percent: Mapped[int] = mapped_column(Integer, nullable=False)
    price_tolerance_amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    alerts: Mapped[bool] = mapped_column(Boolean, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class PurchaseRow(Base):
    """A direct purchase: bought without a purchase order (t_0078)."""

    __tablename__ = "payables_purchases"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[str] = mapped_column(Text, nullable=False)
    vendor_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("payables_vendors.id"))
    status: Mapped[str] = mapped_column(Text, nullable=False)
    purchased_on: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False)
    total: Mapped[int] = mapped_column(BigInteger, nullable=False)
    location_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    vendor_reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tracking: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    status_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    received_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    received_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="person")
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class PurchaseLineRow(Base):
    __tablename__ = "payables_purchase_lines"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    purchase_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("payables_purchases.id"))
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    item_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_cost: Mapped[int] = mapped_column(BigInteger, nullable=False)
    purchase_unit: Mapped[str] = mapped_column(Text, nullable=False, default="")
    units_per: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    lot: Mapped[str] = mapped_column(Text, nullable=False, default="")
    expires_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    serials: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    movement_ids: Mapped[list[UUID]] = mapped_column(ARRAY(_ID), nullable=False, default=list)
