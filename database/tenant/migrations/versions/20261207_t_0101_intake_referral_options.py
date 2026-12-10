"""Intake's referral and document options (master prompt v4, wave 3, builder G).

- `intake_options` (new): one row per organization with its referral and document options
  as one JSON object: near copies from every route, urgent referrals first, receipt
  confirmations, a PDF's own text, page clean-up, the stop when no approved rule covers
  the payer, the NPI lookup before asking the doctor, retention (on or off and the
  periods), and the payers Same or Similar does not apply to, with the reason. No row:
  every option is off. Nothing is backfilled. No patient data.
- `intake_fax_flags` (new): what Intake noticed on each fax as it read it: urgent words,
  handwriting, the language, missing pages, the referral source (a directory id and name)
  and why it could not be read. No patient data.
- `intake_receipts` (new): receipt confirmations to a referral's sender: a draft until a
  person sends or cancels it, the fax number from the directory, the words (they name no
  patient) and what came of the send.
- `intake_retention_items` and `intake_retention_runs` (new): what the retention job
  deleted (a fax's files, an order's read values), so nothing is deleted twice, and each
  run with its counts and periods. Only added to.

Revision ID: t_0101
Revises: t_0100
Create Date: 2026-12-07
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0101"
down_revision: str | None = "t_0099"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.intake_options (
    tenant_id uuid PRIMARY KEY,
    data jsonb NOT NULL
        CONSTRAINT intake_options_object CHECK (jsonb_typeof(data) = 'object'),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

CREATE TABLE public.intake_fax_flags (
    fax_id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    data jsonb NOT NULL
        CONSTRAINT intake_fax_flags_object CHECK (jsonb_typeof(data) = 'object'),
    urgent boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE INDEX intake_fax_flags_urgent ON public.intake_fax_flags (tenant_id) WHERE urgent;

CREATE TABLE public.intake_receipts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    fax_id uuid NOT NULL,
    to_number text NOT NULL CONSTRAINT intake_receipts_number CHECK (to_number ~ '^[0-9]{10}$'),
    words text NOT NULL CONSTRAINT intake_receipts_words CHECK (char_length(words) <= 1000),
    reference text NOT NULL,
    sender_label text NOT NULL DEFAULT '',
    state text NOT NULL DEFAULT 'draft'
        CONSTRAINT intake_receipts_state
        CHECK (state IN ('draft', 'sent', 'failed', 'cancelled', 'blocked')),
    created_at timestamptz NOT NULL,
    decided_at timestamptz,
    decided_by uuid,
    sent_reference text NOT NULL DEFAULT '',
    problem text NOT NULL DEFAULT '',
    CONSTRAINT intake_receipts_one_per_fax UNIQUE (tenant_id, fax_id)
);
CREATE INDEX intake_receipts_by_state ON public.intake_receipts (tenant_id, state, created_at);

CREATE TABLE public.intake_retention_runs (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    at timestamptz NOT NULL,
    by_user uuid,
    faxes integer NOT NULL CONSTRAINT intake_retention_runs_faxes CHECK (faxes >= 0),
    orders integer NOT NULL CONSTRAINT intake_retention_runs_orders CHECK (orders >= 0),
    fax_days integer NOT NULL,
    case_days integer NOT NULL
);
CREATE INDEX intake_retention_runs_at ON public.intake_retention_runs (tenant_id, at DESC);

CREATE TABLE public.intake_retention_items (
    tenant_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT intake_retention_items_kind CHECK (kind IN ('fax', 'order')),
    item_id uuid NOT NULL,
    run_id uuid NOT NULL REFERENCES public.intake_retention_runs (id) DEFERRABLE INITIALLY DEFERRED,
    deleted_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, kind, item_id)
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
