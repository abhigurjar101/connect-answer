"""Billing tables for working claims, paper forms, provider-level adjustments, statement
cycles, facility invoices and balance reminders (tenant migration t_0071). They live in
the tenant's own database. Comments, prints, provider-level adjustments and facility
payments are only ever added: a trigger refuses changing or removing one."""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, Date, DateTime, Identity, Integer, Text, Uuid
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class ClaimHoldRow(Base):
    __tablename__ = "billing_claim_holds"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    claim_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    placed_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    placed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    until: Mapped[date | None] = mapped_column(Date, nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    released_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    release_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class ClaimNoteRow(Base):
    __tablename__ = "billing_claim_notes"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    claim_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    follow_up_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    closed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class NoteCommentRow(Base):
    __tablename__ = "billing_claim_note_comments"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    note_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class AppealRow(Base):
    __tablename__ = "billing_appeals"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    claim_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    level: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    opened_on: Mapped[date] = mapped_column(Date, nullable=False)
    due_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    sent_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    decided_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    outcome: Mapped[str] = mapped_column(Text, nullable=False, default="")
    recovered_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    items: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    audited_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    classification: Mapped[str] = mapped_column(Text, nullable=False, default="")
    dme_mac: Mapped[str] = mapped_column(Text, nullable=False, default="")
    case_id: Mapped[str] = mapped_column(Text, nullable=False, default="")


class ClaimDetailsRow(Base):
    """What a biller types on the old claim page (t_0087)."""

    __tablename__ = "billing_claim_details"

    claim_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    date_needed: Mapped[date | None] = mapped_column(Date, nullable=True)
    audit_status: Mapped[str] = mapped_column(Text, nullable=False, default="")
    void_reason_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    delay_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    box_10d: Mapped[str] = mapped_column(Text, nullable=False, default="")
    box_10: Mapped[str] = mapped_column(Text, nullable=False, default="")
    box_24ia: Mapped[str] = mapped_column(Text, nullable=False, default="")
    box_24jb: Mapped[str] = mapped_column(Text, nullable=False, default="")
    eclaims_attachment: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    attachment_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    zero_on_void: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    lop: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class AssignmentRow(Base):
    __tablename__ = "billing_claim_assignments"

    claim_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    assigned_to: Mapped[UUID] = mapped_column(_ID, nullable=False)
    assigned_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    assigned_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class WriteOffBatchRow(Base):
    __tablename__ = "billing_writeoff_batches"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    proposed_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    decided_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    decision_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="USD")


class WriteOffItemRow(Base):
    __tablename__ = "billing_writeoff_items"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    batch_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    claim_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    charge_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    posted_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")


class ClaimPrintRow(Base):
    __tablename__ = "billing_claim_prints"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    claim_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    form: Mapped[str] = mapped_column(Text, nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    printed_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    data_only: Mapped[bool] = mapped_column(Boolean, nullable=False)
    pages: Mapped[int] = mapped_column(Integer, nullable=False)
    printed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    document_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class PayerFormRow(Base):
    __tablename__ = "billing_payer_forms"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    payer_id: Mapped[str] = mapped_column(Text, primary_key=True)
    form: Mapped[str] = mapped_column(Text, nullable=False)
    type_of_bill: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    edi_payer_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    filing_code: Mapped[str] = mapped_column(Text, nullable=False, default="")


class WorkSettingsRow(Base):
    __tablename__ = "billing_work_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    small_balance_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1000)
    small_balance_days: Mapped[int] = mapped_column(Integer, nullable=False, default=90)
    print_offset_x: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    print_offset_y: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reminders_on: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reminder_days: Mapped[list[int]] = mapped_column(ARRAY(Integer), nullable=False)
    reminder_minimum_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=500)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ProviderAdjustmentRow(Base):
    __tablename__ = "billing_provider_adjustments"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    remittance_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class StatementCycleRow(Base):
    __tablename__ = "billing_statement_cycles"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    day_of_month: Mapped[int] = mapped_column(Integer, nullable=False)
    minimum_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    max_statements: Mapped[int] = mapped_column(Integer, nullable=False)
    due_in_days: Mapped[int] = mapped_column(Integer, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    disclaimer: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class StatementRunRow(Base):
    __tablename__ = "billing_statement_runs"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    cycle_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    run_on: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    statements: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    prepared_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sent_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    sent_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    emailed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    print_document_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class StatementDetailRow(Base):
    __tablename__ = "billing_statement_details"

    invoice_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    aging: Mapped[list[int]] = mapped_column(ARRAY(BigInteger), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    run_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    cycle_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    disclaimer: Mapped[str] = mapped_column(Text, nullable=False, default="")
    insurance_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)


class StatementPrintRow(Base):
    __tablename__ = "billing_statement_prints"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    invoice_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    printed_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    document_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    printed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    run_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class FacilityInvoiceRow(Base):
    __tablename__ = "billing_facility_invoices"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[str] = mapped_column(Text, nullable=False)
    facility_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    facility_name: Mapped[str] = mapped_column(Text, nullable=False)
    issued_on: Mapped[date] = mapped_column(Date, nullable=False)
    due_on: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="USD")
    document_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    void_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class FacilityLineRow(Base):
    __tablename__ = "billing_facility_invoice_lines"

    invoice_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    charge_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    from_party: Mapped[str] = mapped_column(Text, nullable=False)
    paid_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)


class FacilityPaymentRow(Base):
    __tablename__ = "billing_facility_payments"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    invoice_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reference: Mapped[str] = mapped_column(Text, nullable=False)
    received_on: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class BalanceReminderRow(Base):
    __tablename__ = "billing_balance_reminders"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    invoice_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    day: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    owed_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
