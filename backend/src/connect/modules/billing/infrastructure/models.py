"""Billing tables. They live in the tenant's own database.

A schedule names its payer by the payer's id in coverage and its branch by id, with no
foreign key into another module's tables; so does an estimate its contact, order, policy
and eligibility result. Versions, lines and estimates are only ever added: a trigger
refuses changing or removing one.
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
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class FeeScheduleRow(Base):
    __tablename__ = "billing_fee_schedules"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    payer_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    region: Mapped[str] = mapped_column(Text, nullable=False, default="")
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="USD")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False, default="standard")
    comments: Mapped[str] = mapped_column(Text, nullable=False, default="")
    plan_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    billing_entity_id: Mapped[str] = mapped_column(Text, nullable=False, default="")


class FeeVersionRow(Base):
    __tablename__ = "billing_fee_versions"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    schedule_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    needs_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class FeeVersionDecisionRow(Base):
    """A second person's decision on a version that waited (t_0107). Only added to."""

    __tablename__ = "billing_fee_version_decisions"

    version_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    decision: Mapped[str] = mapped_column(Text, nullable=False)
    decided_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    decided_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")


class PricingSettingsRow(Base):
    """The approval switch and contract precedence (t_0107)."""

    __tablename__ = "billing_pricing_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    versions_need_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    contract_precedence: Mapped[str] = mapped_column(Text, nullable=False, default="warn")
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class FeeImportMapRow(Base):
    """A saved column map for fee schedule spreadsheets (t_0107)."""

    __tablename__ = "billing_fee_import_maps"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    columns: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class FeeLineRow(Base):
    __tablename__ = "billing_fee_lines"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    version_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    price_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    charge_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    allowed_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    authorization_required: Mapped[bool] = mapped_column(Boolean, nullable=False)
    max_units: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    modifiers: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    rental_month_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rental_month_to: Mapped[int | None] = mapped_column(Integer, nullable=True)
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    cost_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    alert: Mapped[str] = mapped_column(Text, nullable=False, default="")
    narrative: Mapped[str] = mapped_column(Text, nullable=False, default="")
    preferred: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    medicare_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class FeePackageRow(Base):
    __tablename__ = "billing_fee_packages"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    order_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    price_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class MedicarePeriodRow(Base):
    __tablename__ = "billing_medicare_periods"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rates: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rural_zips: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rates_file: Mapped[str] = mapped_column(Text, nullable=False, default="")
    zips_file: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class MedicareRateRow(Base):
    __tablename__ = "billing_medicare_rates"

    period_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    code: Mapped[str] = mapped_column(Text, primary_key=True)
    modifiers: Mapped[str] = mapped_column(Text, primary_key=True)
    state: Mapped[str] = mapped_column(Text, primary_key=True)
    rural: Mapped[bool] = mapped_column(Boolean, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    cents: Mapped[int] = mapped_column(BigInteger, nullable=False)


class MedicareZipCodeRow(Base):
    """The organization's own Medicare ZIP codes (t_0086)."""

    __tablename__ = "billing_medicare_zip_codes"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    schedule_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    zip: Mapped[str] = mapped_column(Text, nullable=False)
    region: Mapped[str] = mapped_column(Text, nullable=False, default="")
    cba: Mapped[str] = mapped_column(Text, nullable=False, default="")
    cba_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rural: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class MedicareZipRow(Base):
    __tablename__ = "billing_medicare_rural_zips"

    period_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    zip: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)


class ShareEstimateRow(Base):
    __tablename__ = "billing_share_estimates"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    policy_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    eligibility_result_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    payer_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="USD")
    allowed_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    patient_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    payer_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    rule: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    steps: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    lines: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    rule_set_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    rule_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    unknown: Mapped[str] = mapped_column(Text, nullable=False, default="")


class ChargeRow(Base):
    __tablename__ = "billing_charges"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_item_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    modifiers: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    price_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    units: Mapped[int] = mapped_column(Integer, nullable=False)
    rental_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    service_from: Mapped[date] = mapped_column(Date, nullable=False)
    service_to: Mapped[date] = mapped_column(Date, nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    allowed_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="USD")
    party: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    authorization_required: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    max_units: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    schedule_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    version_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    line_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    price_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    void_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(Text, nullable=False, default="person")
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class RentalRow(Base):
    __tablename__ = "billing_rentals"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_item_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    cap_months: Mapped[int] = mapped_column(Integer, nullable=False)
    months_charged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class ClaimRow(Base):
    __tablename__ = "billing_claims"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[str] = mapped_column(Text, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    level: Mapped[str] = mapped_column(Text, nullable=False)
    payer_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    policy_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    frequency: Mapped[str] = mapped_column(Text, nullable=False)
    billing_branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    billing_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    billing_npi: Mapped[str] = mapped_column(Text, nullable=False, default="")
    prescriber_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    prescriber_npi: Mapped[str] = mapped_column(Text, nullable=False, default="")
    diagnoses_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    total_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="USD")
    original_claim_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    primary_claim_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    status_changed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    submitted_how: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    queued_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    payer_claim_number: Mapped[str] = mapped_column(Text, nullable=False, default="")
    scrubbed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    findings: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(Text, nullable=False, default="person")
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    # t_0102 (wave 3): copied from the order.
    referring_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    referring_npi: Mapped[str] = mapped_column(Text, nullable=False, default="")
    contract_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ClaimLineRow(Base):
    __tablename__ = "billing_claim_lines"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    claim_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    charge_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    modifiers: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    units: Mapped[int] = mapped_column(Integer, nullable=False)
    service_from: Mapped[date] = mapped_column(Date, nullable=False)
    service_to: Mapped[date] = mapped_column(Date, nullable=False)
    rental_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    authorization_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    authorization_number: Mapped[str] = mapped_column(Text, nullable=False, default="")
    diagnosis_pointers: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), nullable=False, default=list
    )
    units_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class ClaimHistoryRow(Base):
    __tablename__ = "billing_claim_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    claim_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    from_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_status: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class LedgerEntryRow(Base):
    __tablename__ = "billing_ledger"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    posting_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    party: Mapped[str] = mapped_column(Text, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    charge_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    claim_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    claim_line_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="USD")
    reverses_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    remittance_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    remittance_line_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    payment_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    refund_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    group_code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reason_code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")


class CounterRow(Base):
    __tablename__ = "billing_counters"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    series: Mapped[str] = mapped_column(Text, primary_key=True)
    next_value: Mapped[int] = mapped_column(BigInteger, nullable=False)


class BillingSettingsRow(Base):
    __tablename__ = "billing_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    rental_cap_months: Mapped[int] = mapped_column(Integer, nullable=False, default=13)
    scrub: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    scrub_words: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class BatchRow(Base):
    __tablename__ = "billing_claim_batches"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[str] = mapped_column(Text, nullable=False)
    clearinghouse: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    claim_ids: Mapped[list[UUID]] = mapped_column(ARRAY(_ID), nullable=False, default=list)
    total_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    assigned_to: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    submitted_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class AckRow(Base):
    __tablename__ = "billing_claim_acks"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    claim_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    payer_claim_number: Mapped[str] = mapped_column(Text, nullable=False, default="")
    codes: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")


class RemittanceRow(Base):
    __tablename__ = "billing_remittances"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    reference: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    payer_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    paid_on: Mapped[date] = mapped_column(Date, nullable=False)
    total_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="USD")
    trace_number: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(Text, nullable=False)
    deposit_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    received_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    posted_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    edi_file_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class RemittanceLineRow(Base):
    __tablename__ = "billing_remittance_lines"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    remittance_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    claim_number: Mapped[str] = mapped_column(Text, nullable=False, default="")
    payer_claim_number: Mapped[str] = mapped_column(Text, nullable=False, default="")
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    modifiers: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    service_from: Mapped[date] = mapped_column(Date, nullable=False)
    service_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    units: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    billed_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    paid_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    adjustments: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    claim_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    claim_line_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    posted_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class DepositRow(Base):
    __tablename__ = "billing_deposits"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[str] = mapped_column(Text, nullable=False)
    deposited_on: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    closed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    assigned_to: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    needed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    cancel_order: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class CursorRow(Base):
    __tablename__ = "billing_cursors"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class PaymentRequestRow(Base):
    """A link to pay at the provider. Intake's payments (`intake_payments`) are kept here
    as requests on the Intake case. No card data."""

    __tablename__ = "billing_payment_requests"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    record_type: Mapped[str] = mapped_column(Text, nullable=False, default="intake_case")
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="USD")
    status: Mapped[str] = mapped_column(Text, nullable=False)
    session_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    url: Mapped[str] = mapped_column(Text, nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    invoice_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    instalment_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    payment_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    fee_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    branch_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)


class PaymentRow(Base):
    __tablename__ = "billing_payments"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    refunded_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="USD")
    method: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    provider_ref: Mapped[str] = mapped_column(Text, nullable=False)
    request_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    deposit_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    received_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    fee_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    order_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    branch_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)


class RefundRow(Base):
    __tablename__ = "billing_refunds"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    payment_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    provider_ref: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class InvoiceRow(Base):
    __tablename__ = "billing_patient_invoices"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[str] = mapped_column(Text, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    issued_on: Mapped[date] = mapped_column(Date, nullable=False)
    due_on: Mapped[date] = mapped_column(Date, nullable=False)
    total_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="USD")
    status: Mapped[str] = mapped_column(Text, nullable=False)
    document_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    message_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class InvoiceLineRow(Base):
    __tablename__ = "billing_patient_invoice_lines"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    invoice_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    charge_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    service_from: Mapped[date | None] = mapped_column(Date, nullable=True)


class PaymentPlanRow(Base):
    __tablename__ = "billing_payment_plans"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    total_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="USD")
    status: Mapped[str] = mapped_column(Text, nullable=False)
    cancel_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class InstalmentRow(Base):
    __tablename__ = "billing_plan_instalments"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    plan_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    due_on: Mapped[date] = mapped_column(Date, nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    raised_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class SavedCardRow(Base):
    """A card the payment provider keeps for a patient: its token and what may be shown.
    Never the card number."""

    __tablename__ = "billing_saved_cards"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    token: Mapped[str] = mapped_column(Text, nullable=False)
    brand: Mapped[str] = mapped_column(Text, nullable=False, default="")
    last4: Mapped[str] = mapped_column(Text, nullable=False, default="")
    exp_month: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    exp_year: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    removed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    removed_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class PaymentAgreementRow(Base):
    """A patient's written agreement to charges on a saved card, as accepted."""

    __tablename__ = "billing_payment_agreements"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    record_type: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    accepted_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    ip: Mapped[str] = mapped_column(Text, nullable=False, default="")
    user_agent: Mapped[str] = mapped_column(Text, nullable=False, default="")
    revoked_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class CardArrangementRow(Base):
    __tablename__ = "billing_card_arrangements"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    record_type: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    choice: Mapped[str] = mapped_column(Text, nullable=False)
    total_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    keep_card: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    session_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    url: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(Text, nullable=False)
    card_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    charge_agreement_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    rental_agreement_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    rental_month_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    rental_status: Mapped[str] = mapped_column(Text, nullable=False, default="none")
    rental_next_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    rental_months: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stop_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class CardChargeRow(Base):
    __tablename__ = "billing_card_charges"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    arrangement_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    due_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    tries: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_try_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    payment_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    last_code: Mapped[str] = mapped_column(Text, nullable=False, default="")


class CardChargeAttemptRow(Base):
    """Each try at a charge, with our key and the provider's answer. Only ever added."""

    __tablename__ = "billing_card_charge_attempts"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    charge_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    card_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    key: Mapped[str] = mapped_column(Text, nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    provider_ref: Mapped[str] = mapped_column(Text, nullable=False, default="")
    payment_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
