"""Intake tables. They live in the tenant's own database.

The authorizations and their log moved to `coverage` in wave 1, step 6 (t_0023), and so
did the coverage a case found: a case keeps the id of its eligibility result. A fax's file
and its page versions moved to `documents` in step 7 (t_0024): a fax keeps the id of its
document. Orders and their items moved to `orders` in step 8 (t_0025): a case keeps the
order's id, and `intake_order_facts` keeps what only Intake uses of an order. Its "Needs you"
items, notes and mailbox seen marks moved to `workqueue` in step 9 (t_0026). Its message
wording and the record of its messages moved to `messaging` in wave 2, step 1 (t_0027).
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, DateTime, Identity, Integer, LargeBinary, Text, Uuid
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class IntakeAgentRow(Base):
    __tablename__ = "intake_agents"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    hired_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    hired_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    branch: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    inbox_checked_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class IntakeAccuracyRow(Base):
    """An organization's accuracy switches (t_0088): the send permission per channel at
    Suggest and the new stops, as one JSON object. No patient detail. No row: today's
    behavior."""

    __tablename__ = "intake_accuracy"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class IntakeCounterRow(Base):
    __tablename__ = "intake_counters"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    prefix: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[int] = mapped_column(BigInteger, nullable=False)


class IntakeFaxRow(Base):
    __tablename__ = "intake_faxes"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    sender: Mapped[str] = mapped_column(Text, nullable=False, default="")
    document_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    """The fax's file, a document kept by `documents` (no foreign key)."""
    received_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    problem: Mapped[str] = mapped_column(Text, nullable=False, default="")
    priority: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tag: Mapped[str] = mapped_column(Text, nullable=False, default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    assigned_to: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reject_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    split_from: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    merged_into: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    # The inbox (t_0050): the email's subject and body as the cover note, sealed; and what
    # finds a near copy of an earlier fax.
    cover_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    first_pages: Mapped[str] = mapped_column(Text, nullable=False, default="")
    copy_of: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    copy_cleared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class IntakeOrderFactsRow(Base):
    """What only Intake uses of an order. The order itself, its items and its sealed medical
    part are kept by `orders` (wave 1, step 8, t_0025); this row has the order's id and no
    foreign key."""

    __tablename__ = "intake_order_facts"

    order_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    new_setup: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    signed_date: Mapped[str] = mapped_column(Text, nullable=False, default="")
    payer_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    authorization_number: Mapped[str] = mapped_column(Text, nullable=False, default="")
    authorization_expires: Mapped[str] = mapped_column(Text, nullable=False, default="")
    expiry_alerted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    same_similar: Mapped[str] = mapped_column(Text, nullable=False, default="")


class IntakeCaseRow(Base):
    __tablename__ = "intake_cases"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    fax_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[str] = mapped_column(Text, nullable=False)
    part: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    documents: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    stage: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    values_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    patient_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    order_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    filed_on: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    payer_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    coverage: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    """Only on a case saved before the coverage was sealed. Read, never written."""
    eligibility_result_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    """The eligibility result the case uses, kept by `coverage` (no foreign key)."""
    share_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    wait_until: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    waiting_for: Mapped[str] = mapped_column(Text, nullable=False, default="")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    retries: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    marks: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    missing: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    shadow: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    assigned_to: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    form_reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # The client's process the case follows (t_0048): a rule set kept by `rules`.
    process_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    process_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    process_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    entered: Mapped[str] = mapped_column(Text, nullable=False, default="")
    step_since: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    custom_step: Mapped[str] = mapped_column(Text, nullable=False, default="")
    priority: Mapped[str] = mapped_column(Text, nullable=False, default="")
    assigned_role: Mapped[str] = mapped_column(Text, nullable=False, default="")
    board: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    # What the lists need of the sealed values, kept beside them on every save (t_0061):
    # the order's confidence, keyed fingerprints of the patient's name words and date of
    # birth, and the Numbers page's field counts. Empty on an order saved before.
    confidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    name_prints: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)
    field_counts: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


class IntakeActivityRow(Base):
    __tablename__ = "intake_activity"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    case_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    # Filled by the database, so two lines written in the same instant keep their order.
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    sub: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)


class IntakeActionRow(Base):
    __tablename__ = "intake_actions"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    case_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    problem: Mapped[str] = mapped_column(Text, nullable=False, default="")


class IntakeOpportunityRuleRow(Base):
    __tablename__ = "intake_opportunity_rules"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    icd_prefix: Mapped[str] = mapped_column(Text, nullable=False)
    suggestion: Mapped[str] = mapped_column(Text, nullable=False)


class IntakeOpportunityRow(Base):
    __tablename__ = "intake_opportunities"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    case_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    patient_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    suggestion: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    dismissed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class IntakeSignatureRow(Base):
    """One document a patient signed. Never changed or deleted: a trigger refuses both.
    The name, the drawing, the text, the IP address and the browser are sealed."""

    __tablename__ = "intake_signatures"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    case_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    document: Mapped[str] = mapped_column(Text, nullable=False)
    version_hash: Mapped[str] = mapped_column(Text, nullable=False)
    template_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    signed_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    record_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)


class IntakeLinkGuardRow(Base):
    """How one order's patient links were used: wrong dates of birth, the feedback."""

    __tablename__ = "intake_link_guards"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    case_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    wrong: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    today: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    day_started: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    blocked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    feedback_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class IntakeLcdReferenceRow(Base):
    """Medicare's current LCDs, as the last load of CMS's coverage database found them: the
    newest version of each, for people writing and approving base rule sets. Business
    reference text: no patient data."""

    __tablename__ = "intake_lcd_references"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    lcd_id: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    effective: Mapped[str] = mapped_column(Text, nullable=False, default="")
    contractors: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    hcpcs: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(Text, nullable=False, default="")
    loaded_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class IntakeFieldCheckRow(Base):
    """One field a person checked (t_0051): right or wrong, and what it was judged by. The
    values before and after and the label in front of the value are sealed together."""

    __tablename__ = "intake_field_checks"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    case_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    fax_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    field: Mapped[str] = mapped_column(Text, nullable=False)
    document: Mapped[str] = mapped_column(Text, nullable=False)
    method: Mapped[str] = mapped_column(Text, nullable=False)
    level: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_right: Mapped[bool] = mapped_column(Boolean, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    checked_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    detail_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)


class IntakeLearningRow(Base):
    """What Intake keeps for learning and oversight (t_0051): settings, suggestions decided,
    reader hints, test cases, audits, weekly summaries, opportunities decided. `data` holds
    no patient detail; `sealed` may."""

    __tablename__ = "intake_learning"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    key: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    case_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    decided_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class IntakeCallRow(Base):
    """One try of a Voice AI call (t_0052). The number dialled, the transcript, the
    recording reference, the values and the times offered are sealed together."""

    __tablename__ = "intake_calls"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    case_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    review: Mapped[str] = mapped_column(Text, nullable=False, default="none")
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    to_label: Mapped[str] = mapped_column(Text, nullable=False, default="")
    number_key: Mapped[str] = mapped_column(Text, nullable=False)
    script_version: Mapped[str] = mapped_column(Text, nullable=False)
    provider_call_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    outcome: Mapped[str] = mapped_column(Text, nullable=False, default="")
    due_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    placed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    requested_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    decided_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class IntakeCallSettingsRow(Base):
    """A client's Voice AI call settings (t_0052). No patient detail."""

    __tablename__ = "intake_call_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class IntakeBoardViewRow(Base):
    """A saved view of the order board (t_0058): its owner, name, the board filters as
    JSON and whether the team sees it. No patient detail."""

    __tablename__ = "intake_board_views"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    owner_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    shared: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
