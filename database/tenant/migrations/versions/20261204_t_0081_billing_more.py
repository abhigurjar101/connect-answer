"""Billing, more: fees, code lists, EOBs read from documents, receipt files, a claim's
clinical answers, custom check wording and two more clearinghouse choices.

- `billing_settings` gains `scrub_words`: the organization's own wording of a claim check.
- `billing_edi_setup` may choose `esolutions` or `sftp` (a clearinghouse's SFTP mailbox).
- `billing_fee_rules`: cancellation fees per order type and the late fee (off by default).
- `billing_fees`: each cancellation fee, late fee and penalty, with the charge it made;
  one per kind and what it is for. Waiving keeps the row, with who and why.
- `billing_adjustment_codes`: CARC, RARC and the organization's posting codes, loaded by
  a person from the public lists. Switched off, never deleted.
- `billing_eob_files`, `billing_eob_content`: EOB documents and what reading them found,
  sealed (they name patients).
- `billing_receipt_files`, `billing_receipt_content`: check images and EOB pages kept on
  a remittance, payment or deposit, sealed. Content never changes; removal is recorded.
- `billing_claim_clinical`: a claim's clinical answers, sealed.

Revision ID: t_0081
Revises: t_0080
Create Date: 2026-12-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0081"
down_revision: str | None = "t_0080"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.billing_settings
    ADD COLUMN scrub_words jsonb NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE public.billing_edi_setup DROP CONSTRAINT billing_edi_setup_clearinghouse;
ALTER TABLE public.billing_edi_setup ADD CONSTRAINT billing_edi_setup_clearinghouse
    CHECK (clearinghouse IN ('', 'none', 'files', 'fake', 'optum', 'availity',
                             'esolutions', 'sftp'));

CREATE TABLE public.billing_fee_rules (
    tenant_id uuid PRIMARY KEY,
    cancellation jsonb NOT NULL DEFAULT '[]'::jsonb,
    late_enabled boolean NOT NULL DEFAULT false,
    late_basis text NOT NULL DEFAULT 'flat'
        CONSTRAINT billing_fee_rules_basis CHECK (late_basis IN ('flat', 'percent')),
    late_amount_cents bigint NOT NULL DEFAULT 0 CHECK (late_amount_cents >= 0),
    late_percent integer NOT NULL DEFAULT 0 CHECK (late_percent BETWEEN 0 AND 10000),
    late_after_days integer NOT NULL DEFAULT 30 CHECK (late_after_days BETWEEN 0 AND 365),
    late_min_balance_cents bigint NOT NULL DEFAULT 100 CHECK (late_min_balance_cents >= 0),
    late_repeat_days integer NOT NULL DEFAULT 0 CHECK (late_repeat_days BETWEEN 0 AND 365),
    late_max_count integer NOT NULL DEFAULT 1 CHECK (late_max_count BETWEEN 1 AND 24),
    late_code text NOT NULL DEFAULT 'LATEFEE',
    penalty_code text NOT NULL DEFAULT 'PENALTY',
    updated_at timestamptz,
    updated_by uuid
);

CREATE TABLE public.billing_fees (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    kind text NOT NULL
        CONSTRAINT billing_fees_kind CHECK (kind IN ('cancellation', 'late', 'penalty')),
    key text NOT NULL,
    charge_id uuid NOT NULL REFERENCES public.billing_charges (id),
    order_id uuid NOT NULL,
    invoice_id uuid,
    code text NOT NULL,
    amount_cents bigint NOT NULL CHECK (amount_cents > 0),
    reason text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT 'active'
        CONSTRAINT billing_fees_status CHECK (status IN ('active', 'waived')),
    created_at timestamptz NOT NULL,
    by_user uuid,
    by_module text NOT NULL DEFAULT '',
    waived_at timestamptz,
    waived_by uuid,
    waive_reason text NOT NULL DEFAULT '',
    CONSTRAINT billing_fees_waived CHECK (status <> 'waived' OR waive_reason <> '')
);
CREATE UNIQUE INDEX billing_fees_once ON public.billing_fees (tenant_id, kind, key);
CREATE INDEX billing_fees_contact_idx ON public.billing_fees (tenant_id, contact_id, created_at);

CREATE TABLE public.billing_adjustment_codes (
    tenant_id uuid NOT NULL,
    kind text NOT NULL
        CONSTRAINT billing_adjustment_codes_kind CHECK (kind IN ('carc', 'rarc', 'posting')),
    code text NOT NULL,
    description text NOT NULL,
    starts_on date,
    ends_on date,
    active boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, kind, code)
);

CREATE TABLE public.billing_eob_files (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name_sealed bytea NOT NULL,
    content_type text NOT NULL,
    size integer NOT NULL CHECK (size > 0),
    page_count integer NOT NULL DEFAULT 0,
    status text NOT NULL
        CONSTRAINT billing_eob_files_status
        CHECK (status IN ('uploaded', 'read', 'posted', 'set_aside')),
    draft_sealed bytea,
    read_at timestamptz,
    remittance_id uuid REFERENCES public.billing_remittances (id),
    posted_at timestamptz,
    posted_by uuid,
    reason text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    by_user uuid
);
CREATE INDEX billing_eob_files_idx ON public.billing_eob_files (tenant_id, status, created_at);

CREATE TABLE public.billing_eob_content (
    file_id uuid PRIMARY KEY REFERENCES public.billing_eob_files (id),
    tenant_id uuid NOT NULL,
    sealed bytea NOT NULL
);
CREATE TRIGGER billing_eob_content_kept
    BEFORE UPDATE OR DELETE ON public.billing_eob_content
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();

CREATE TABLE public.billing_receipt_files (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    record_kind text NOT NULL
        CONSTRAINT billing_receipt_files_kind
        CHECK (record_kind IN ('remittance', 'payment', 'deposit')),
    record_id uuid NOT NULL,
    name_sealed bytea NOT NULL,
    content_type text NOT NULL,
    size integer NOT NULL CHECK (size > 0),
    at timestamptz NOT NULL,
    by_user uuid,
    removed_at timestamptz,
    removed_by uuid,
    remove_reason text NOT NULL DEFAULT '',
    CONSTRAINT billing_receipt_files_removed CHECK (removed_at IS NULL OR remove_reason <> '')
);
CREATE INDEX billing_receipt_files_idx
    ON public.billing_receipt_files (tenant_id, record_kind, record_id, at);

CREATE TABLE public.billing_receipt_content (
    file_id uuid PRIMARY KEY REFERENCES public.billing_receipt_files (id),
    tenant_id uuid NOT NULL,
    sealed bytea NOT NULL
);
CREATE TRIGGER billing_receipt_content_kept
    BEFORE UPDATE OR DELETE ON public.billing_receipt_content
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();

CREATE TABLE public.billing_claim_clinical (
    claim_id uuid PRIMARY KEY REFERENCES public.billing_claims (id),
    tenant_id uuid NOT NULL,
    sealed bytea NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
