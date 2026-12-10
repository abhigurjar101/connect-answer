"""Billing clearinghouse and remittances (wave 4, step 3): claim batches, acknowledgements,
remittances with their lines, deposits and the clearinghouse cursors.

New tables, nothing renamed:

- `billing_claim_batches`: one batch of claims sent to the clearinghouse, with its
  reference, or kept as failed with the clearinghouse's message.
- `billing_claim_acks`: each acknowledgement of a claim (accepted or rejected, with the
  payer's claim number and codes). Only added.
- `billing_remittances`: a payer's remittance, from the clearinghouse or typed by a person,
  once per source and reference (the database holds it), with its deposit.
- `billing_remittance_lines`: each line as it came, the claim line it was matched to, and
  whether it was posted, denied or waits for a person.
- `billing_deposits`: remittances (and, from step 4, patient payments) that reached the bank
  together; once closed it does not change.
- `billing_cursors`: where the clearinghouse jobs left off.

The ledger's remittance columns now refer to these tables.

Revision ID: t_0036
Revises: t_0035
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0036"
down_revision: str | None = "t_0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.billing_claim_batches (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    number text NOT NULL,
    clearinghouse text NOT NULL,
    status text NOT NULL CONSTRAINT billing_claim_batches_status CHECK (status IN ('sent', 'failed')),
    reference text NOT NULL DEFAULT '',
    message text NOT NULL DEFAULT '',
    claim_ids uuid[] NOT NULL DEFAULT '{}',
    total_cents bigint NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL,
    CONSTRAINT billing_claim_batches_number_unique UNIQUE (tenant_id, number)
);

CREATE TABLE public.billing_claim_acks (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    claim_id uuid NOT NULL REFERENCES public.billing_claims (id),
    state text NOT NULL CONSTRAINT billing_claim_acks_state CHECK (state IN ('accepted', 'rejected')),
    at timestamptz NOT NULL,
    payer_claim_number text NOT NULL DEFAULT '',
    codes text[] NOT NULL DEFAULT '{}',
    message text NOT NULL DEFAULT ''
);
CREATE INDEX billing_claim_acks_claim_idx ON public.billing_claim_acks (tenant_id, claim_id, at);
CREATE TRIGGER billing_claim_acks_kept
    BEFORE UPDATE OR DELETE ON public.billing_claim_acks
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();

CREATE TABLE public.billing_deposits (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    number text NOT NULL,
    deposited_on date NOT NULL,
    status text NOT NULL CONSTRAINT billing_deposits_status CHECK (status IN ('open', 'closed')),
    branch_id uuid,
    note text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    created_by uuid,
    closed_at timestamptz,
    closed_by uuid,
    CONSTRAINT billing_deposits_number_unique UNIQUE (tenant_id, number),
    CONSTRAINT billing_deposits_closed CHECK ((status = 'closed') = (closed_at IS NOT NULL))
);

CREATE TABLE public.billing_remittances (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    reference text NOT NULL CONSTRAINT billing_remittances_reference CHECK (reference <> ''),
    source text NOT NULL
        CONSTRAINT billing_remittances_source CHECK (source IN ('clearinghouse', 'manual')),
    payer_id text NOT NULL DEFAULT '',
    paid_on date NOT NULL,
    total_cents bigint NOT NULL,
    currency text NOT NULL DEFAULT 'USD'
        CONSTRAINT billing_remittances_currency CHECK (currency ~ '^[A-Z]{3}$'),
    trace_number text NOT NULL DEFAULT '',
    status text NOT NULL CONSTRAINT billing_remittances_status
        CHECK (status IN ('received', 'posted', 'partly_posted')),
    deposit_id uuid REFERENCES public.billing_deposits (id),
    received_at timestamptz NOT NULL,
    posted_at timestamptz,
    by_user uuid,
    note text NOT NULL DEFAULT '',
    CONSTRAINT billing_remittances_once UNIQUE (tenant_id, source, reference)
);
CREATE INDEX billing_remittances_status_idx
    ON public.billing_remittances (tenant_id, status, received_at);

CREATE TABLE public.billing_remittance_lines (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    remittance_id uuid NOT NULL REFERENCES public.billing_remittances (id),
    number integer NOT NULL,
    claim_number text NOT NULL DEFAULT '',
    payer_claim_number text NOT NULL DEFAULT '',
    kind text NOT NULL CONSTRAINT billing_remittance_lines_kind CHECK (kind IN ('payment', 'reversal')),
    code text NOT NULL,
    modifiers text[] NOT NULL DEFAULT '{}',
    service_from date NOT NULL,
    service_to date,
    units integer NOT NULL DEFAULT 1,
    billed_cents bigint NOT NULL,
    paid_cents bigint NOT NULL,
    adjustments jsonb NOT NULL DEFAULT '[]',
    status text NOT NULL CONSTRAINT billing_remittance_lines_status
        CHECK (status IN ('matched', 'unmatched', 'posted', 'denied')),
    claim_id uuid REFERENCES public.billing_claims (id),
    claim_line_id uuid REFERENCES public.billing_claim_lines (id),
    message text NOT NULL DEFAULT '',
    posted_at timestamptz,
    CONSTRAINT billing_remittance_lines_unique UNIQUE (remittance_id, number),
    CONSTRAINT billing_remittance_lines_match
        CHECK (status = 'unmatched' OR claim_line_id IS NOT NULL)
);
CREATE INDEX billing_remittance_lines_claim_idx
    ON public.billing_remittance_lines (tenant_id, claim_line_id);

CREATE TABLE public.billing_cursors (
    tenant_id uuid NOT NULL,
    kind text NOT NULL,
    value text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL,
    CONSTRAINT billing_cursors_pkey PRIMARY KEY (tenant_id, kind)
);

ALTER TABLE public.billing_ledger
    ADD CONSTRAINT billing_ledger_remittance_fk
        FOREIGN KEY (remittance_id) REFERENCES public.billing_remittances (id),
    ADD CONSTRAINT billing_ledger_remittance_line_fk
        FOREIGN KEY (remittance_line_id) REFERENCES public.billing_remittance_lines (id);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
