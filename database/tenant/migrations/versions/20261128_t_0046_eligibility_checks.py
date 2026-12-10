"""Eligibility checks, in coverage.

New tables, named for the module:

- `coverage_eligibility_checks`: one check of a person's coverage with a payer, through the
  eligibility provider: its state, what it was asked for and why, the payer's answer
  normalised, the decision code made, and links to the policy, the contact, an order or
  the asking record. What was sent about the person, the answer and the provider's raw
  answer are sealed; the request, the member at the payer and the member id have keyed
  fingerprints.
- `coverage_eligibility_moves`: every move and decision of a check, only ever added.
- `coverage_eligibility_batches`: many checks asked at once.
- `coverage_eligibility_settings`: an organization's eligibility settings.
- `coverage_eligibility_usage`: what the checks used, by day, payer, kind and outcome.

`coverage_payers` gains the eligibility provider's id for a payer, when it is not the
payer's own id. An eligibility result may now be recorded by hand on a check (`manual`), and
`workqueue_items` may be raised by coverage. Forward-only.

Revision ID: t_0046
Revises: t_0045
Create Date: 2026-11-28
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0046"
down_revision: str | None = "t_0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.coverage_payers
    ADD COLUMN eligibility_payer_id text NOT NULL DEFAULT '';

ALTER TABLE public.coverage_eligibility_results
    DROP CONSTRAINT coverage_eligibility_results_source;
ALTER TABLE public.coverage_eligibility_results
    ADD CONSTRAINT coverage_eligibility_results_source
    CHECK (source IN ('payer', 'phone', 'manual', 'legacy'));

CREATE TABLE public.coverage_eligibility_batches (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL,
    reason text NOT NULL,
    total integer NOT NULL CONSTRAINT coverage_eligibility_batches_total CHECK (total > 0),
    created_at timestamptz NOT NULL,
    created_by uuid
);

CREATE TABLE public.coverage_eligibility_checks (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    state text NOT NULL CONSTRAINT coverage_eligibility_checks_state
        CHECK (state IN ('requested', 'waiting_for_details', 'queued', 'in_progress',
                         'complete', 'payer_error', 'rejected', 'needs_person', 'cancelled')),
    payer_id text NOT NULL,
    source_payer_id text NOT NULL,
    source text NOT NULL,
    service_types jsonb NOT NULL,
    service_date date NOT NULL,
    requested_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    provider_npi text NOT NULL DEFAULT '',
    contact_id uuid,
    policy_id uuid,
    order_id uuid,
    branch_id uuid,
    batch_id uuid REFERENCES public.coverage_eligibility_batches (id),
    asked_for_type text NOT NULL DEFAULT '',
    asked_for_id uuid,
    reason text NOT NULL CONSTRAINT coverage_eligibility_checks_reason
        CHECK (reason IN ('asked', 'batch', 'intake', 'before_delivery', 'before_appointment',
                          'monthly_rental', 'monthly_resupply', 'policy_changed', 'stale',
                          'other_policy')),
    requested_by uuid,
    forced boolean NOT NULL DEFAULT false,
    attempts integer NOT NULL DEFAULT 0,
    polls integer NOT NULL DEFAULT 0,
    next_try_at timestamptz,
    reference text NOT NULL DEFAULT '',
    status_code text NOT NULL DEFAULT '',
    missing jsonb NOT NULL DEFAULT '[]',
    problems jsonb NOT NULL DEFAULT '[]',
    coverage text NOT NULL DEFAULT ''
        CONSTRAINT coverage_eligibility_checks_coverage
        CHECK (coverage IN ('', 'active', 'inactive', 'unknown')),
    result_id uuid,
    confidence integer CONSTRAINT coverage_eligibility_checks_confidence
        CHECK (confidence BETWEEN 0 AND 100),
    reasons jsonb NOT NULL DEFAULT '[]',
    decision text NOT NULL DEFAULT ''
        CONSTRAINT coverage_eligibility_checks_decision
        CHECK (decision IN ('', 'clear', 'unclear', 'manual_needed', 'manual', 'accepted',
                            'not_usable')),
    work_item_id uuid,
    manual boolean NOT NULL DEFAULT false,
    previous_check_id uuid,
    difference_codes jsonb NOT NULL DEFAULT '[]',
    proposal jsonb,
    share_estimate_id uuid,
    simulated boolean NOT NULL DEFAULT false,
    completed_at timestamptz,
    calls integer NOT NULL DEFAULT 0,
    note text NOT NULL DEFAULT '',
    request_hash bytea NOT NULL,
    member_hash bytea NOT NULL,
    member_id_hash bytea,
    details_sealed bytea NOT NULL,
    answer_sealed bytea,
    raw_sealed bytea
);
CREATE INDEX coverage_eligibility_checks_request_idx
    ON public.coverage_eligibility_checks (tenant_id, request_hash, requested_at DESC);
CREATE INDEX coverage_eligibility_checks_member_idx
    ON public.coverage_eligibility_checks (tenant_id, member_hash, completed_at DESC);
CREATE INDEX coverage_eligibility_checks_member_id_idx
    ON public.coverage_eligibility_checks (tenant_id, member_id_hash);
CREATE INDEX coverage_eligibility_checks_due_idx
    ON public.coverage_eligibility_checks (tenant_id, next_try_at)
    WHERE state IN ('queued', 'in_progress', 'payer_error');
CREATE INDEX coverage_eligibility_checks_policy_idx
    ON public.coverage_eligibility_checks (tenant_id, policy_id, completed_at DESC);
CREATE INDEX coverage_eligibility_checks_contact_idx
    ON public.coverage_eligibility_checks (tenant_id, contact_id, requested_at DESC);
CREATE INDEX coverage_eligibility_checks_list_idx
    ON public.coverage_eligibility_checks (tenant_id, requested_at DESC);
CREATE INDEX coverage_eligibility_checks_batch_idx
    ON public.coverage_eligibility_checks (tenant_id, batch_id) WHERE batch_id IS NOT NULL;

CREATE TABLE public.coverage_eligibility_moves (
    id uuid PRIMARY KEY,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    tenant_id uuid NOT NULL,
    check_id uuid NOT NULL REFERENCES public.coverage_eligibility_checks (id),
    at timestamptz NOT NULL,
    from_state text,
    to_state text NOT NULL,
    by_user uuid,
    why text NOT NULL DEFAULT ''
);
CREATE INDEX coverage_eligibility_moves_check_idx
    ON public.coverage_eligibility_moves (tenant_id, check_id, at, seq);

CREATE TABLE public.coverage_eligibility_settings (
    tenant_id uuid PRIMARY KEY,
    body jsonb NOT NULL,
    updated_at timestamptz,
    updated_by uuid
);

CREATE TABLE public.coverage_eligibility_usage (
    tenant_id uuid NOT NULL,
    day date NOT NULL,
    payer_id text NOT NULL,
    kind text NOT NULL CONSTRAINT coverage_eligibility_usage_kind
        CHECK (kind IN ('check_started', 'provider_call')),
    outcome text NOT NULL,
    count integer NOT NULL CONSTRAINT coverage_eligibility_usage_count CHECK (count >= 0),
    PRIMARY KEY (tenant_id, day, payer_id, kind, outcome)
);

ALTER TABLE public.workqueue_items DROP CONSTRAINT workqueue_items_source;
ALTER TABLE public.workqueue_items ADD CONSTRAINT workqueue_items_source
    CHECK (source IN ('person', 'intake', 'orders', 'scheduling', 'inventory', 'billing',
                      'resupply', 'compliance', 'crm', 'payables', 'integrations', 'coverage',
                      'legacy'));
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
