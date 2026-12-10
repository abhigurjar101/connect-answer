"""The AI Intake employee.

Faxes, the order cases made from them, patients, orders, the "Needs you" inbox, the live
activity list, qualification rules, the fee schedule, payers, and the record of every write
to a system outside Connect Answer.

Patient details, the values read from a fax and the choices shown to a person are sealed
with the organization's data key. The `*_hash` columns are keyed fingerprints of a sealed
value, so a patient can be found by name, date of birth or member ID without opening rows.

Revision ID: t_0009
Revises: t_0008
Create Date: 2026-11-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0009"
down_revision: str | None = "t_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.intake_agents (
    tenant_id uuid PRIMARY KEY,
    hired_at timestamptz NOT NULL,
    hired_by uuid NOT NULL,
    settings jsonb NOT NULL,
    branch jsonb NOT NULL,
    updated_at timestamptz NOT NULL
);

CREATE TABLE public.intake_counters (
    tenant_id uuid NOT NULL,
    prefix text NOT NULL,
    value bigint NOT NULL,
    PRIMARY KEY (tenant_id, prefix)
);

CREATE TABLE public.intake_faxes (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    source text NOT NULL CONSTRAINT intake_faxes_source CHECK (source IN ('email', 'upload')),
    sender text NOT NULL DEFAULT '',
    file_key text NOT NULL,
    content_type text NOT NULL,
    received_at timestamptz NOT NULL,
    state text NOT NULL CONSTRAINT intake_faxes_state
        CHECK (state IN ('received', 'sorted', 'failed', 'rejected')),
    page_count integer NOT NULL DEFAULT 0,
    problem text NOT NULL DEFAULT '',
    priority text NOT NULL DEFAULT '',
    tag text NOT NULL DEFAULT '',
    comment text NOT NULL DEFAULT '',
    assigned_to uuid,
    reject_reason text NOT NULL DEFAULT ''
);
CREATE INDEX intake_faxes_recent_idx ON public.intake_faxes (tenant_id, received_at DESC);

CREATE TABLE public.intake_patients (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    details_sealed bytea NOT NULL,
    first_hash bytea NOT NULL,
    last_hash bytea NOT NULL,
    dob_hash bytea NOT NULL,
    member_hash bytea,
    consent_text boolean NOT NULL DEFAULT false,
    consent_email boolean NOT NULL DEFAULT false,
    contact_sealed bytea,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE INDEX intake_patients_dob_idx ON public.intake_patients (tenant_id, dob_hash);
CREATE INDEX intake_patients_member_idx ON public.intake_patients (tenant_id, member_hash);

CREATE TABLE public.intake_orders (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    patient_id uuid NOT NULL REFERENCES public.intake_patients(id),
    number text NOT NULL,
    items jsonb NOT NULL,
    state text NOT NULL CONSTRAINT intake_orders_state
        CHECK (state IN ('open', 'done', 'cancelled')),
    new_setup boolean NOT NULL,
    physician_name text NOT NULL DEFAULT '',
    physician_npi text NOT NULL DEFAULT '',
    order_date text NOT NULL DEFAULT '',
    signed_date text NOT NULL DEFAULT '',
    payer_id text NOT NULL DEFAULT '',
    authorization_number text NOT NULL DEFAULT '',
    authorization_expires text NOT NULL DEFAULT '',
    expiry_alerted boolean NOT NULL DEFAULT false,
    same_similar text NOT NULL DEFAULT '',
    external_id text NOT NULL DEFAULT '',
    details jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL,
    CONSTRAINT intake_orders_number_unique UNIQUE (tenant_id, number)
);
CREATE INDEX intake_orders_patient_idx ON public.intake_orders (tenant_id, patient_id);

CREATE TABLE public.intake_cases (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    fax_id uuid NOT NULL REFERENCES public.intake_faxes(id),
    number text NOT NULL,
    part integer NOT NULL,
    kind text NOT NULL,
    documents jsonb NOT NULL,
    stage text NOT NULL,
    state text NOT NULL CONSTRAINT intake_cases_state
        CHECK (state IN ('running', 'needs_person', 'waiting', 'done', 'closed')),
    reason text,
    detail text NOT NULL DEFAULT '',
    values_sealed bytea,
    patient_id uuid REFERENCES public.intake_patients(id),
    order_id uuid REFERENCES public.intake_orders(id),
    filed_on uuid REFERENCES public.intake_orders(id),
    payer_id text NOT NULL DEFAULT '',
    coverage jsonb,
    share_cents integer,
    wait_until timestamptz,
    waiting_for text NOT NULL DEFAULT '',
    attempts integer NOT NULL DEFAULT 0,
    retries integer NOT NULL DEFAULT 0,
    reference text NOT NULL DEFAULT '',
    marks jsonb NOT NULL,
    missing jsonb NOT NULL,
    shadow boolean NOT NULL DEFAULT false,
    assigned_to uuid,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT intake_cases_number_unique UNIQUE (tenant_id, number)
);
CREATE INDEX intake_cases_recent_idx ON public.intake_cases (tenant_id, created_at DESC);
CREATE INDEX intake_cases_due_idx ON public.intake_cases (tenant_id, state, wait_until);
CREATE INDEX intake_cases_patient_idx ON public.intake_cases (tenant_id, patient_id);
CREATE INDEX intake_cases_order_idx ON public.intake_cases (tenant_id, order_id);

CREATE TABLE public.intake_items (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    case_id uuid NOT NULL REFERENCES public.intake_cases(id) ON DELETE CASCADE,
    reason text NOT NULL,
    sub text NOT NULL,
    stage text NOT NULL,
    detail text NOT NULL DEFAULT '',
    choices_sealed bytea NOT NULL,
    state text NOT NULL CONSTRAINT intake_items_state
        CHECK (state IN ('open', 'resolved', 'withdrawn')),
    assigned_to uuid,
    created_at timestamptz NOT NULL,
    resolved_at timestamptz,
    resolved_by uuid,
    resolution text NOT NULL DEFAULT ''
);
CREATE INDEX intake_items_open_idx ON public.intake_items (tenant_id, state, created_at);
CREATE INDEX intake_items_case_idx ON public.intake_items (case_id);

CREATE TABLE public.intake_activity (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    case_id uuid REFERENCES public.intake_cases(id) ON DELETE CASCADE,
    at timestamptz NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    sub text NOT NULL,
    kind text NOT NULL CONSTRAINT intake_activity_kind
        CHECK (kind IN ('done', 'flag', 'info', 'shadow')),
    text text NOT NULL
);
CREATE INDEX intake_activity_recent_idx ON public.intake_activity (tenant_id, seq DESC);
CREATE INDEX intake_activity_case_idx ON public.intake_activity (case_id, seq DESC);

CREATE TABLE public.intake_rule_sets (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    source text NOT NULL CONSTRAINT intake_rule_sets_source CHECK (source IN ('medicare', 'client')),
    hcpcs text NOT NULL,
    payer_id text NOT NULL DEFAULT '',
    version integer NOT NULL,
    name text NOT NULL DEFAULT '',
    requirements jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT intake_rule_sets_version_unique UNIQUE (tenant_id, source, hcpcs, payer_id, version)
);

CREATE TABLE public.intake_fee_lines (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    payer_id text NOT NULL DEFAULT '',
    hcpcs text NOT NULL,
    charge_cents integer NOT NULL CONSTRAINT intake_fee_lines_charge CHECK (charge_cents >= 0),
    authorization_required boolean NOT NULL,
    begins text NOT NULL DEFAULT '',
    ends text NOT NULL DEFAULT '',
    max_units integer NOT NULL DEFAULT 0
);
CREATE INDEX intake_fee_lines_code_idx ON public.intake_fee_lines (tenant_id, hcpcs);

CREATE TABLE public.intake_payers (
    tenant_id uuid NOT NULL,
    payer_id text NOT NULL,
    name text NOT NULL,
    aliases jsonb NOT NULL,
    route text NOT NULL DEFAULT '',
    medicare boolean NOT NULL DEFAULT false,
    PRIMARY KEY (tenant_id, payer_id)
);

CREATE TABLE public.intake_actions (
    key text PRIMARY KEY,
    tenant_id uuid NOT NULL,
    case_id uuid NOT NULL REFERENCES public.intake_cases(id) ON DELETE CASCADE,
    kind text NOT NULL,
    state text NOT NULL CONSTRAINT intake_actions_state
        CHECK (state IN ('started', 'confirmed', 'failed')),
    started_at timestamptz NOT NULL,
    reference text NOT NULL DEFAULT '',
    problem text NOT NULL DEFAULT ''
);

CREATE TABLE public.intake_opportunity_rules (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    icd_prefix text NOT NULL,
    suggestion text NOT NULL
);

CREATE TABLE public.intake_opportunities (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    case_id uuid NOT NULL REFERENCES public.intake_cases(id) ON DELETE CASCADE,
    patient_id uuid NOT NULL REFERENCES public.intake_patients(id),
    suggestion text NOT NULL,
    created_at timestamptz NOT NULL,
    dismissed boolean NOT NULL DEFAULT false
);

CREATE TABLE public.intake_notes (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    case_id uuid NOT NULL REFERENCES public.intake_cases(id) ON DELETE CASCADE,
    kind text NOT NULL DEFAULT '',
    reason text NOT NULL DEFAULT '',
    severity text NOT NULL DEFAULT '',
    text_sealed bytea NOT NULL,
    state text NOT NULL CONSTRAINT intake_notes_state CHECK (state IN ('open', 'closed')),
    assigned_to uuid,
    needed_by text NOT NULL DEFAULT '',
    created_by uuid NOT NULL,
    created_at timestamptz NOT NULL,
    closed_at timestamptz,
    closed_by uuid
);
CREATE INDEX intake_notes_case_idx ON public.intake_notes (case_id, created_at);
CREATE INDEX intake_notes_open_idx ON public.intake_notes (tenant_id, state, needed_by);

CREATE TABLE public.intake_lists (
    tenant_id uuid NOT NULL,
    key text NOT NULL,
    options jsonb NOT NULL,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, key)
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
