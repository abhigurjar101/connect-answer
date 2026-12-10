"""Billing extras: clearinghouse files and setup, claim statuses, billing options and
deposits reopened; pricing extras (line cost, alert, claim note, default price type,
Medicare allowed; schedule kinds; packages; the Medicare fee schedule by state and ZIP).

- `billing_edi_setup`: one organization's clearinghouse (environment default, none, claim
  files by hand, or a connected one) and its submitter identity. No credential.
- `billing_edi_files`: every claim file sent and response file received, sealed (it names
  patients), with what reading it found. Content never changes; only its status moves.
- `billing_claim_statuses`: a payer's 277 answers about a claim. Only added.
- `billing_options`: whether a closed deposit may be reopened (off by default), the
  default modifier, and whether clean claims are released by themselves (off).
- `billing_deposit_reopenings`: each reopening of a closed deposit, by whom and why. Only
  added.
- `billing_payer_forms` gains the payer's id at the clearinghouse and the claim filing code.
- `billing_fee_schedules` gains a kind; `billing_fee_lines` gains cost, alert, claim note,
  default price type and Medicare allowed (columns added with defaults: versions and lines
  stay as they were).
- `billing_fee_packages`: codes priced together.
- `billing_medicare_periods`, `billing_medicare_rates`, `billing_medicare_rural_zips`: the
  public DMEPOS fee schedule a person loads per period. No one's records.

Payables, for outside providers' invoices:

- `payables_bills` gains `adjusted` (what adjustments by reason took off; never more than
  the lines) and the status `closed` (an invoice settled with nothing owed, with a reason).
- `payables_invoice_files`, `payables_invoice_content`, `payables_invoice_pages`: invoice
  files (name and content sealed: they may name patients) and each page's state.
- `payables_notes`: notes on a vendor or a bill, sealed. Only added.
- `payables_bill_adjustments`: each adjustment, by reason. Only added.
- `payables_order_links`: a bill line linked to the order (and item) it was for.
- `payables_invoice_rules`: what an organization requires before a bill is approved, and
  whether a same-date same-amount bill is refused as a likely duplicate (on by default).

Revision ID: t_0080
Revises: t_0079
Create Date: 2026-12-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0080"
down_revision: str | None = "t_0079"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.billing_edi_setup (
    tenant_id uuid PRIMARY KEY,
    clearinghouse text NOT NULL DEFAULT ''
        CONSTRAINT billing_edi_setup_clearinghouse
        CHECK (clearinghouse IN ('', 'none', 'files', 'fake', 'optum', 'availity')),
    submitter_id text NOT NULL DEFAULT '',
    submitter_name text NOT NULL DEFAULT '',
    contact_name text NOT NULL DEFAULT '',
    contact_phone text NOT NULL DEFAULT '',
    receiver_id text NOT NULL DEFAULT '',
    receiver_name text NOT NULL DEFAULT '',
    usage text NOT NULL DEFAULT 'production'
        CONSTRAINT billing_edi_setup_usage CHECK (usage IN ('test', 'production')),
    status_requests boolean NOT NULL DEFAULT false,
    status_after_days integer NOT NULL DEFAULT 21
        CONSTRAINT billing_edi_setup_days CHECK (status_after_days BETWEEN 1 AND 365),
    validate_before_sending boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

CREATE TABLE public.billing_edi_files (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    direction text NOT NULL CONSTRAINT billing_edi_files_direction
        CHECK (direction IN ('sent', 'received')),
    kind text NOT NULL,
    name text NOT NULL CONSTRAINT billing_edi_files_name CHECK (name <> ''),
    status text NOT NULL CONSTRAINT billing_edi_files_status
        CHECK (status IN ('ready', 'uploaded', 'processed', 'failed', 'kept')),
    size integer NOT NULL CONSTRAINT billing_edi_files_size CHECK (size >= 0),
    content_sealed bytea NOT NULL,
    clearinghouse text NOT NULL DEFAULT '',
    batch_id uuid,
    claim_ids uuid[] NOT NULL DEFAULT '{}',
    control_number text NOT NULL DEFAULT '',
    summary text NOT NULL DEFAULT '',
    by_user uuid,
    created_at timestamptz NOT NULL,
    processed_at timestamptz,
    uploaded_at timestamptz,
    uploaded_by uuid,
    CONSTRAINT billing_edi_files_uploaded
        CHECK (status <> 'uploaded' OR uploaded_at IS NOT NULL)
);
CREATE INDEX billing_edi_files_list_idx
    ON public.billing_edi_files (tenant_id, created_at DESC);
CREATE UNIQUE INDEX billing_edi_files_received_name
    ON public.billing_edi_files (tenant_id, clearinghouse, name)
    WHERE direction = 'received' AND clearinghouse <> '';

CREATE FUNCTION public.billing_edi_files_kept() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'a claim file is kept';
    END IF;
    IF NEW.content_sealed IS DISTINCT FROM OLD.content_sealed
        OR NEW.direction IS DISTINCT FROM OLD.direction
        OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
        OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'a claim file does not change';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER billing_edi_files_kept
    BEFORE UPDATE OR DELETE ON public.billing_edi_files
    FOR EACH ROW EXECUTE FUNCTION public.billing_edi_files_kept();

CREATE TABLE public.billing_claim_statuses (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    claim_id uuid NOT NULL REFERENCES public.billing_claims (id),
    category text NOT NULL,
    status_code text NOT NULL DEFAULT '',
    at timestamptz NOT NULL,
    source text NOT NULL CONSTRAINT billing_claim_statuses_source
        CHECK (source IN ('request', 'file')),
    payer_claim_number text NOT NULL DEFAULT '',
    paid_cents bigint,
    message text NOT NULL DEFAULT ''
);
CREATE INDEX billing_claim_statuses_claim_idx
    ON public.billing_claim_statuses (tenant_id, claim_id, at);
CREATE TRIGGER billing_claim_statuses_kept
    BEFORE UPDATE OR DELETE ON public.billing_claim_statuses
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();

CREATE TABLE public.billing_options (
    tenant_id uuid PRIMARY KEY,
    deposit_reopen boolean NOT NULL DEFAULT false,
    default_modifier text NOT NULL DEFAULT '' CHECK (default_modifier ~ '^([A-Z0-9]{2})?$'),
    release_clean_claims boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

CREATE TABLE public.billing_deposit_reopenings (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    deposit_id uuid NOT NULL REFERENCES public.billing_deposits (id),
    reason text NOT NULL CONSTRAINT billing_deposit_reopenings_reason CHECK (reason <> ''),
    by_user uuid NOT NULL,
    at timestamptz NOT NULL
);
CREATE INDEX billing_deposit_reopenings_deposit_idx
    ON public.billing_deposit_reopenings (tenant_id, deposit_id, at);
CREATE TRIGGER billing_deposit_reopenings_kept
    BEFORE UPDATE OR DELETE ON public.billing_deposit_reopenings
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();

ALTER TABLE public.billing_payer_forms
    ADD COLUMN edi_payer_id text NOT NULL DEFAULT '',
    ADD COLUMN filing_code text NOT NULL DEFAULT ''
        CONSTRAINT billing_payer_forms_filing
        CHECK (filing_code IN ('', 'MB', 'MA', 'MC', 'CI', 'BL', 'HM', 'VA', 'CH', 'WC',
                               'AM', 'OF', 'ZZ', '16', 'LM', 'DS', 'TV', 'FI'));

-- Fee schedules: a kind. Fee lines: cost, alert, claim note, default price type, Medicare.
ALTER TABLE billing_fee_schedules
    ADD COLUMN kind text NOT NULL DEFAULT 'standard'
        CHECK (kind IN ('standard', 'medicare', 'va'));
ALTER TABLE billing_fee_lines
    ADD COLUMN cost_cents bigint CHECK (cost_cents IS NULL OR cost_cents >= 0),
    ADD COLUMN alert text NOT NULL DEFAULT '' CHECK (length(alert) <= 200),
    ADD COLUMN narrative text NOT NULL DEFAULT '' CHECK (length(narrative) <= 80),
    ADD COLUMN preferred boolean NOT NULL DEFAULT false,
    ADD COLUMN medicare_allowed boolean NOT NULL DEFAULT false;

-- Packages: codes priced together.
CREATE TABLE billing_fee_packages (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
    order_type text NOT NULL DEFAULT '',
    price_cents bigint CHECK (price_cents IS NULL OR price_cents >= 0),
    active boolean NOT NULL DEFAULT true,
    note text NOT NULL DEFAULT '',
    items jsonb NOT NULL CHECK (jsonb_typeof(items) = 'array'),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    updated_by uuid
);
CREATE UNIQUE INDEX billing_fee_packages_name ON billing_fee_packages (tenant_id, lower(name));

-- The public Medicare DMEPOS fee schedule, loaded by a person per period. No one's records.
CREATE TABLE billing_medicare_periods (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    starts_on date NOT NULL,
    name text NOT NULL DEFAULT '',
    rates integer NOT NULL DEFAULT 0 CHECK (rates >= 0),
    rural_zips integer NOT NULL DEFAULT 0 CHECK (rural_zips >= 0),
    rates_file text NOT NULL DEFAULT '',
    zips_file text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    created_by uuid,
    updated_at timestamptz,
    UNIQUE (tenant_id, starts_on)
);
CREATE TABLE billing_medicare_rates (
    period_id uuid NOT NULL REFERENCES billing_medicare_periods (id) ON DELETE CASCADE,
    tenant_id uuid NOT NULL,
    code text NOT NULL,
    modifiers text NOT NULL DEFAULT '',
    state text NOT NULL CHECK (state ~ '^[A-Z]{2}$'),
    rural boolean NOT NULL,
    cents bigint NOT NULL CHECK (cents >= 0),
    PRIMARY KEY (period_id, code, modifiers, state, rural)
);
CREATE TABLE billing_medicare_rural_zips (
    period_id uuid NOT NULL REFERENCES billing_medicare_periods (id) ON DELETE CASCADE,
    tenant_id uuid NOT NULL,
    zip text NOT NULL CHECK (zip ~ '^[0-9]{5}$'),
    PRIMARY KEY (period_id, zip)
);

ALTER TABLE public.payables_bills DROP CONSTRAINT payables_bills_status;
ALTER TABLE public.payables_bills ADD CONSTRAINT payables_bills_status
    CHECK (status IN ('entered', 'matched', 'approved', 'scheduled', 'paid', 'void', 'closed'));
ALTER TABLE public.payables_bills ADD COLUMN adjusted bigint NOT NULL DEFAULT 0;
ALTER TABLE public.payables_bills ADD CONSTRAINT payables_bills_adjusted
    CHECK (adjusted >= 0 AND adjusted <= total);
ALTER TABLE public.payables_bills ADD CONSTRAINT payables_bills_closed
    CHECK (status <> 'closed' OR status_reason <> '');

CREATE TABLE public.payables_invoice_files (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name_sealed bytea NOT NULL,
    content_type text NOT NULL CONSTRAINT payables_invoice_files_type
        CHECK (content_type IN ('application/pdf', 'image/tiff', 'image/png', 'image/jpeg')),
    size bigint NOT NULL CONSTRAINT payables_invoice_files_size
        CHECK (size BETWEEN 1 AND 20971520),
    page_count integer NOT NULL CONSTRAINT payables_invoice_files_pages
        CHECK (page_count BETWEEN 1 AND 500),
    status text NOT NULL CONSTRAINT payables_invoice_files_status
        CHECK (status IN ('received', 'in_review', 'done', 'rejected')),
    vendor_id uuid REFERENCES public.payables_vendors (id),
    by_user uuid,
    reason text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE INDEX payables_invoice_files_idx
    ON public.payables_invoice_files (tenant_id, status, created_at DESC);

CREATE TABLE public.payables_invoice_content (
    file_id uuid PRIMARY KEY REFERENCES public.payables_invoice_files (id),
    tenant_id uuid NOT NULL,
    sealed bytea NOT NULL
);
CREATE TRIGGER payables_invoice_content_kept
    BEFORE UPDATE OR DELETE ON public.payables_invoice_content
    FOR EACH ROW EXECUTE FUNCTION public.payables_kept();

CREATE TABLE public.payables_invoice_pages (
    file_id uuid NOT NULL REFERENCES public.payables_invoice_files (id),
    number integer NOT NULL CONSTRAINT payables_invoice_pages_number CHECK (number >= 1),
    tenant_id uuid NOT NULL,
    status text NOT NULL CONSTRAINT payables_invoice_pages_status
        CHECK (status IN ('waiting', 'billed', 'rejected')),
    bill_id uuid REFERENCES public.payables_bills (id),
    reason text NOT NULL DEFAULT '',
    by_user uuid,
    updated_at timestamptz,
    CONSTRAINT payables_invoice_pages_pkey PRIMARY KEY (file_id, number),
    CONSTRAINT payables_invoice_pages_billed CHECK ((status = 'billed') = (bill_id IS NOT NULL)),
    CONSTRAINT payables_invoice_pages_rejected CHECK (status <> 'rejected' OR reason <> '')
);
CREATE INDEX payables_invoice_pages_bill_idx
    ON public.payables_invoice_pages (tenant_id, bill_id) WHERE bill_id IS NOT NULL;

CREATE TABLE public.payables_notes (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT payables_notes_kind CHECK (kind IN ('vendor', 'bill')),
    record_id uuid NOT NULL,
    text_sealed bytea NOT NULL,
    at timestamptz NOT NULL,
    by_user uuid
);
CREATE INDEX payables_notes_idx ON public.payables_notes (tenant_id, kind, record_id, at);
CREATE TRIGGER payables_notes_kept
    BEFORE UPDATE OR DELETE ON public.payables_notes
    FOR EACH ROW EXECUTE FUNCTION public.payables_kept();

CREATE TABLE public.payables_bill_adjustments (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    bill_id uuid NOT NULL REFERENCES public.payables_bills (id),
    line_id uuid REFERENCES public.payables_bill_lines (id),
    amount bigint NOT NULL CONSTRAINT payables_bill_adjustments_amount CHECK (amount > 0),
    reason text NOT NULL CONSTRAINT payables_bill_adjustments_reason
        CHECK (reason IN ('price', 'quantity', 'not_ordered', 'damaged', 'duplicate',
                          'discount', 'contract', 'other')),
    note_sealed bytea,
    at timestamptz NOT NULL,
    by_user uuid
);
CREATE INDEX payables_bill_adjustments_idx
    ON public.payables_bill_adjustments (tenant_id, bill_id, at);
CREATE TRIGGER payables_bill_adjustments_kept
    BEFORE UPDATE OR DELETE ON public.payables_bill_adjustments
    FOR EACH ROW EXECUTE FUNCTION public.payables_kept();

CREATE TABLE public.payables_order_links (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    bill_id uuid NOT NULL REFERENCES public.payables_bills (id),
    bill_line_id uuid NOT NULL REFERENCES public.payables_bill_lines (id),
    order_id uuid NOT NULL,
    order_item_id uuid,
    order_number text NOT NULL DEFAULT '',
    at timestamptz NOT NULL,
    by_user uuid
);
CREATE UNIQUE INDEX payables_order_links_once ON public.payables_order_links
    (bill_line_id, order_id, coalesce(order_item_id, '00000000-0000-0000-0000-000000000000'));
CREATE INDEX payables_order_links_bill_idx ON public.payables_order_links (tenant_id, bill_id);
CREATE INDEX payables_order_links_order_idx ON public.payables_order_links (tenant_id, order_id);

CREATE TABLE public.payables_invoice_rules (
    tenant_id uuid PRIMARY KEY,
    required text[] NOT NULL DEFAULT '{}'
        CONSTRAINT payables_invoice_rules_required
        CHECK (required <@ ARRAY['po', 'order_links', 'invoice_file', 'notes']::text[]),
    same_amount_check boolean NOT NULL DEFAULT true,
    updated_at timestamptz,
    updated_by uuid
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
