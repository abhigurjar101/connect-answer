"""Coverage tables. They live in the tenant's own database.

Until wave 1, step 4 the payers were Intake's `intake_payers` (t_0021 renamed it). In step
6 Intake's authorizations and their log became `coverage_authorizations` and
`coverage_authorization_log`, and `coverage_policies`, `coverage_eligibility_results` and
`coverage_authorization_lines` are new (t_0023). Other modules keep a payer's, policy's or
authorization's id without a foreign key, and coverage keeps a contact's id and an order's
id the same way: no module's table points into another's.
"""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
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


class CoveragePayerRow(Base):
    """A payer in the client's list. Business data, in plain columns."""

    __tablename__ = "coverage_payers"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    payer_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    aliases: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    route: Mapped[str] = mapped_column(Text, nullable=False, default="")
    medicare: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    phone: Mapped[str] = mapped_column(Text, nullable=False, default="")
    fax: Mapped[str] = mapped_column(Text, nullable=False, default="")
    claims_address: Mapped[str] = mapped_column(Text, nullable=False, default="")
    website: Mapped[str] = mapped_column(Text, nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    auth_fax: Mapped[str] = mapped_column(Text, nullable=False, default="")
    appeal_days: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="person")
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    eligibility_payer_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    states: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    member_prefixes: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    branch_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    route_ids: Mapped[dict[str, str]] = mapped_column(JSONB, nullable=False, default=dict)
    eligibility_identity: Mapped[dict[str, str]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    member_id_formats: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    """The payer's other details, kept as written (t_0086)."""
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    """The day the payer stops being used (t_0107). Informational."""
    payer_class: Mapped[str] = mapped_column(Text, nullable=False, default="")
    """The payer's class, a code of the `payer_class` list (t_0111, GF1). Empty: none."""


class CoverageEligibilityPayerSettingRow(Base):
    """The organization's own settings for an eligibility provider's payer, or a payer it
    added (t_0086)."""

    __tablename__ = "coverage_eligibility_payer_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    payer_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    payer_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    patient_search: Mapped[str] = mapped_column(Text, nullable=False, default="")
    provider_search: Mapped[str] = mapped_column(Text, nullable=False, default="")
    own: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class CoveragePolicyRow(Base):
    """A person's policy. The member id, group and plan, the subscriber and the benefit
    figures are sealed in `details_sealed`; the member id has a fingerprint."""

    __tablename__ = "coverage_policies"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    level: Mapped[str] = mapped_column(Text, nullable=False)
    payer_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    relationship: Mapped[str] = mapped_column(Text, nullable=False, default="S")
    subscriber_contact_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    starts: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ends: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    member_hash: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    details_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class CoverageResultRow(Base):
    """The result of one eligibility check. The payer's whole answer and who was spoken to
    are sealed in `details_sealed`."""

    __tablename__ = "coverage_eligibility_results"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    payer_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    checked_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    contact_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    policy_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    asked_for_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    asked_for_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    covered: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    in_network: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    copay_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    coinsurance_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    deductible_remaining_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    out_of_pocket_remaining_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    plan_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    call_reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    call_date: Mapped[str] = mapped_column(Text, nullable=False, default="")
    recorded_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    recorded_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    details_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    voided: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    check_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class CoverageAuthorizationRow(Base):
    """One prior authorization request of an order and the payer's decision. The payer's
    words and any clinical text are sealed in `words_sealed`."""

    __tablename__ = "coverage_authorizations"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    case_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    linked_to: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    payer_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    payer_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    number: Mapped[str] = mapped_column(Text, nullable=False, default="")
    submitted_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    decided_on: Mapped[str] = mapped_column(Text, nullable=False, default="")
    starts: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ends: Mapped[str] = mapped_column(Text, nullable=False, default="")
    units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    appeal_by: Mapped[str] = mapped_column(Text, nullable=False, default="")
    checks: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_check: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    asked_doctor_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    reply_filed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    words_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="intake")
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    superseded_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class CoverageAuthOrderRow(Base):
    """Another order an authorization covers, beside its own (t_0079)."""

    __tablename__ = "coverage_authorization_orders"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    authorization_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    order_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    how: Mapped[str] = mapped_column(Text, nullable=False, default="linked")
    linked_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    linked_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class CoverageAuthUseRow(Base):
    """One use of an authorization's units, by order and date of service. Only ever added
    (a trigger refuses a change or a removal)."""

    __tablename__ = "coverage_authorization_usage"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    authorization_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    line_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    hcpcs: Mapped[str] = mapped_column(Text, nullable=False)
    units: Mapped[int] = mapped_column(Integer, nullable=False)
    order_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    service_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class CoverageAuthLineRow(Base):
    """The units of one billing code on an authorization."""

    __tablename__ = "coverage_authorization_lines"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    authorization_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    hcpcs: Mapped[str] = mapped_column(Text, nullable=False)
    units_approved: Mapped[int | None] = mapped_column(Integer, nullable=True)
    units_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    carried_from: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="person")
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    period: Mapped[str] = mapped_column(Text, nullable=False, default="")
    units_per_period: Mapped[int | None] = mapped_column(Integer, nullable=True)


class CoverageAuthLogRow(Base):
    """One attempt to submit or check an authorization, one call with the payer, or one
    status a person recorded. The person's note is sealed; the name of the payer's staff
    member is a business contact."""

    __tablename__ = "coverage_authorization_log"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    case_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    authorization_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    result: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    contact: Mapped[str] = mapped_column(Text, nullable=False, default="")
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    note_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="intake")
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    details: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, default=dict)
    """A submission's portal, units asked for and document kinds; a call's call back day.
    No patient data."""


class CoverageCheckRow(Base):
    """One eligibility check. What was sent about the person, a manual check's details,
    the normalised answer with what changed, and the provider's raw answer are sealed; the
    request, the member at the payer and the member id have keyed fingerprints."""

    __tablename__ = "coverage_eligibility_checks"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    payer_id: Mapped[str] = mapped_column(Text, nullable=False)
    source_payer_id: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    service_types: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    service_date: Mapped[date] = mapped_column(Date, nullable=False)
    requested_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    provider_npi: Mapped[str] = mapped_column(Text, nullable=False, default="")
    contact_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    policy_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    order_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    batch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    asked_for_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    asked_for_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    requested_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    forced: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    polls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_try_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status_code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    missing: Mapped[list[dict[str, str]]] = mapped_column(JSONB, nullable=False, default=list)
    problems: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    coverage: Mapped[str] = mapped_column(Text, nullable=False, default="")
    result_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    confidence: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reasons: Mapped[list[dict[str, object]]] = mapped_column(JSONB, nullable=False, default=list)
    decision: Mapped[str] = mapped_column(Text, nullable=False, default="")
    work_item_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    manual: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    previous_check_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    difference_codes: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    proposal: Mapped[dict[str, object] | None] = mapped_column(JSONB, nullable=True)
    share_estimate_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    completed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    line_picks: Mapped[list[dict[str, str]]] = mapped_column(JSONB, nullable=False, default=list)
    request_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    member_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    member_id_hash: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    details_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    answer_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    raw_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)


class CoverageCheckMoveRow(Base):
    """Every move of a check, and every decision on it. Only ever added."""

    __tablename__ = "coverage_eligibility_moves"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    check_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    from_state: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_state: Mapped[str] = mapped_column(Text, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    why: Mapped[str] = mapped_column(Text, nullable=False, default="")


class CoverageCheckBatchRow(Base):
    __tablename__ = "coverage_eligibility_batches"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    total: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class CoverageCheckSettingsRow(Base):
    __tablename__ = "coverage_eligibility_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    body: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class CoverageCheckUsageRow(Base):
    """What the organization's checks used, by day, payer, kind and outcome: the meter
    eligibility is billed by later."""

    __tablename__ = "coverage_eligibility_usage"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    payer_id: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    outcome: Mapped[str] = mapped_column(Text, primary_key=True)
    count: Mapped[int] = mapped_column(Integer, nullable=False)
