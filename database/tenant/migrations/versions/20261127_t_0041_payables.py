"""Payables (wave 6, step 2): vendors, purchase orders and their lines, receipts, bills and
their lines, payments, credits, the ledger, history, the number series and settings.

New tables, all named for the module; nothing moves from another module:

- `payables_vendors`: who a client buys from. No bank detail has a column: only a sealed
  remittance note and the name of a secret in the secret store.
- `payables_purchase_orders`, `payables_po_lines`: what was ordered, a line optionally
  naming an inventory item (no key into `inventory`), and how much was received.
- `payables_receipts`, `payables_receipt_lines`: what came in, once per key, with the
  inventory movements made.
- `payables_bills`, `payables_bill_lines`: what a vendor billed. One bill number per
  vendor (not void).
- `payables_payments`, `payables_payment_lines`: what a person reports was paid, against
  which bills. This system moves no money.
- `payables_credits`: a vendor's credit notes.
- `payables_ledger`: every movement of what is owed. Only added: a trigger refuses
  changing or removing a row, the sign of each kind is checked, a reversal is the exact
  opposite of the row it reverses and reverses it once, and the two rows that apply a
  credit sum to zero.
- `payables_history`: every status move of a purchase order or a bill. Only added.
- `payables_counters`, `payables_settings`.

`workqueue_items` may now be raised by payables. Forward-only.

Revision ID: t_0041
Revises: t_0040
Create Date: 2026-11-27
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0041"
down_revision: str | None = "t_0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PO = "('draft', 'approved', 'sent', 'partly_received', 'received', 'closed', 'cancelled')"
_BILL = "('entered', 'matched', 'approved', 'scheduled', 'paid', 'void')"
_CURRENCY = "~ '^[A-Z]{3}$'"

_SQL = f"""
CREATE TABLE public.payables_vendors (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL CONSTRAINT payables_vendors_name CHECK (name <> ''),
    code text NOT NULL DEFAULT '',
    email text NOT NULL DEFAULT '',
    phone text NOT NULL DEFAULT '',
    addresses jsonb NOT NULL DEFAULT '[]',
    terms_days integer NOT NULL
        CONSTRAINT payables_vendors_terms CHECK (terms_days BETWEEN 0 AND 365),
    currency text NOT NULL CONSTRAINT payables_vendors_currency CHECK (currency {_CURRENCY}),
    tax_form_received boolean NOT NULL DEFAULT false,
    remittance_note_sealed bytea,
    remittance_secret_ref text NOT NULL DEFAULT ''
        CONSTRAINT payables_vendors_secret_ref
        CHECK (remittance_secret_ref = ''
            OR remittance_secret_ref ~ '^[a-z0-9][a-z0-9-]{{2,126}}$'),
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    source text NOT NULL CONSTRAINT payables_vendors_source CHECK (source IN ('person', 'legacy')),
    legacy_id text
);
CREATE INDEX payables_vendors_name_idx ON public.payables_vendors (tenant_id, name);

CREATE TABLE public.payables_purchase_orders (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    number text NOT NULL,
    vendor_id uuid NOT NULL REFERENCES public.payables_vendors (id),
    status text NOT NULL CONSTRAINT payables_purchase_orders_status CHECK (status IN {_PO}),
    currency text NOT NULL
        CONSTRAINT payables_purchase_orders_currency CHECK (currency {_CURRENCY}),
    total bigint NOT NULL CONSTRAINT payables_purchase_orders_total CHECK (total >= 0),
    expected_on date,
    notes text NOT NULL DEFAULT '',
    status_reason text NOT NULL DEFAULT '',
    approved_by uuid,
    approved_at timestamptz,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    source text NOT NULL
        CONSTRAINT payables_purchase_orders_source CHECK (source IN ('person', 'legacy')),
    legacy_id text,
    CONSTRAINT payables_purchase_orders_approved CHECK (
        status IN ('draft', 'cancelled') OR approved_by IS NOT NULL OR source = 'legacy')
);
CREATE UNIQUE INDEX payables_purchase_orders_number
    ON public.payables_purchase_orders (tenant_id, number);
CREATE INDEX payables_purchase_orders_status_idx
    ON public.payables_purchase_orders (tenant_id, status, created_at);

CREATE TABLE public.payables_po_lines (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    po_id uuid NOT NULL REFERENCES public.payables_purchase_orders (id),
    line_no integer NOT NULL CONSTRAINT payables_po_lines_no CHECK (line_no >= 1),
    item_id uuid,
    description text NOT NULL DEFAULT '',
    quantity integer NOT NULL CONSTRAINT payables_po_lines_quantity CHECK (quantity >= 1),
    unit_cost bigint NOT NULL CONSTRAINT payables_po_lines_cost CHECK (unit_cost >= 0),
    received integer NOT NULL DEFAULT 0
        CONSTRAINT payables_po_lines_received CHECK (received BETWEEN 0 AND quantity),
    CONSTRAINT payables_po_lines_one_no UNIQUE (po_id, line_no)
);

CREATE TABLE public.payables_receipts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    po_id uuid NOT NULL REFERENCES public.payables_purchase_orders (id),
    idempotency_key text NOT NULL,
    received_on date NOT NULL,
    location_id uuid,
    by_user uuid,
    created_at timestamptz NOT NULL
);
CREATE UNIQUE INDEX payables_receipts_one_per_key
    ON public.payables_receipts (tenant_id, idempotency_key);

CREATE TABLE public.payables_receipt_lines (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    receipt_id uuid NOT NULL REFERENCES public.payables_receipts (id),
    po_line_id uuid NOT NULL REFERENCES public.payables_po_lines (id),
    quantity integer NOT NULL CONSTRAINT payables_receipt_lines_quantity CHECK (quantity >= 1),
    lot text NOT NULL DEFAULT '',
    expires_on date,
    serials text[] NOT NULL DEFAULT '{{}}',
    movement_ids uuid[] NOT NULL DEFAULT '{{}}'
);

CREATE TABLE public.payables_bills (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    vendor_id uuid NOT NULL REFERENCES public.payables_vendors (id),
    invoice_number text NOT NULL CONSTRAINT payables_bills_number CHECK (invoice_number <> ''),
    bill_date date NOT NULL,
    due_date date NOT NULL,
    currency text NOT NULL CONSTRAINT payables_bills_currency CHECK (currency {_CURRENCY}),
    total bigint NOT NULL CONSTRAINT payables_bills_total CHECK (total > 0),
    status text NOT NULL CONSTRAINT payables_bills_status CHECK (status IN {_BILL}),
    po_id uuid REFERENCES public.payables_purchase_orders (id),
    notes text NOT NULL DEFAULT '',
    status_reason text NOT NULL DEFAULT '',
    issues jsonb NOT NULL DEFAULT '[]',
    alerted boolean NOT NULL DEFAULT false,
    scheduled_on date,
    entered_by uuid,
    approved_by uuid,
    approved_at timestamptz,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    source text NOT NULL CONSTRAINT payables_bills_source CHECK (source IN ('person', 'legacy')),
    legacy_id text,
    CONSTRAINT payables_bills_due CHECK (due_date >= bill_date),
    CONSTRAINT payables_bills_void CHECK (status <> 'void' OR status_reason <> ''),
    CONSTRAINT payables_bills_approved CHECK (
        status NOT IN ('approved', 'scheduled', 'paid') OR approved_by IS NOT NULL
        OR source = 'legacy')
);
CREATE UNIQUE INDEX payables_bills_one_number
    ON public.payables_bills (tenant_id, vendor_id, lower(invoice_number)) WHERE status <> 'void';
CREATE INDEX payables_bills_status_idx ON public.payables_bills (tenant_id, status, due_date);

CREATE TABLE public.payables_bill_lines (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    bill_id uuid NOT NULL REFERENCES public.payables_bills (id),
    line_no integer NOT NULL CONSTRAINT payables_bill_lines_no CHECK (line_no >= 1),
    po_line_id uuid REFERENCES public.payables_po_lines (id),
    description text NOT NULL DEFAULT '',
    quantity integer NOT NULL CONSTRAINT payables_bill_lines_quantity CHECK (quantity >= 1),
    unit_cost bigint NOT NULL CONSTRAINT payables_bill_lines_cost CHECK (unit_cost >= 0),
    CONSTRAINT payables_bill_lines_one_no UNIQUE (bill_id, line_no)
);

CREATE TABLE public.payables_payments (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    vendor_id uuid NOT NULL REFERENCES public.payables_vendors (id),
    paid_on date NOT NULL,
    method text NOT NULL CONSTRAINT payables_payments_method
        CHECK (method IN ('check', 'ach', 'wire', 'card', 'cash', 'other')),
    reference text NOT NULL DEFAULT '',
    currency text NOT NULL CONSTRAINT payables_payments_currency CHECK (currency {_CURRENCY}),
    total bigint NOT NULL CONSTRAINT payables_payments_total CHECK (total > 0),
    recorded_by uuid,
    voided_at timestamptz,
    void_reason text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    source text NOT NULL CONSTRAINT payables_payments_source CHECK (source IN ('person', 'legacy')),
    legacy_id text,
    CONSTRAINT payables_payments_void CHECK (voided_at IS NULL OR void_reason <> '')
);
CREATE UNIQUE INDEX payables_payments_one_reference
    ON public.payables_payments (tenant_id, vendor_id, method, reference)
    WHERE reference <> '' AND voided_at IS NULL;
CREATE INDEX payables_payments_paid_idx ON public.payables_payments (tenant_id, paid_on);

CREATE TABLE public.payables_payment_lines (
    payment_id uuid NOT NULL REFERENCES public.payables_payments (id),
    bill_id uuid NOT NULL REFERENCES public.payables_bills (id),
    tenant_id uuid NOT NULL,
    amount bigint NOT NULL CONSTRAINT payables_payment_lines_amount CHECK (amount > 0),
    CONSTRAINT payables_payment_lines_pkey PRIMARY KEY (payment_id, bill_id)
);

CREATE TABLE public.payables_credits (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    vendor_id uuid NOT NULL REFERENCES public.payables_vendors (id),
    number text NOT NULL CONSTRAINT payables_credits_number CHECK (number <> ''),
    credit_date date NOT NULL,
    currency text NOT NULL CONSTRAINT payables_credits_currency CHECK (currency {_CURRENCY}),
    amount bigint NOT NULL CONSTRAINT payables_credits_amount CHECK (amount > 0),
    reason text NOT NULL DEFAULT '',
    recorded_by uuid,
    created_at timestamptz NOT NULL,
    source text NOT NULL CONSTRAINT payables_credits_source CHECK (source IN ('person', 'legacy')),
    legacy_id text
);
CREATE UNIQUE INDEX payables_credits_one_number
    ON public.payables_credits (tenant_id, vendor_id, lower(number));

CREATE TABLE public.payables_ledger (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    posting_id uuid NOT NULL,
    at timestamptz NOT NULL,
    kind text NOT NULL CONSTRAINT payables_ledger_kind
        CHECK (kind IN ('bill', 'payment', 'credit', 'credit_applied', 'reversal')),
    vendor_id uuid NOT NULL REFERENCES public.payables_vendors (id),
    amount bigint NOT NULL CONSTRAINT payables_ledger_amount CHECK (amount <> 0),
    currency text NOT NULL CONSTRAINT payables_ledger_currency CHECK (currency {_CURRENCY}),
    bill_id uuid REFERENCES public.payables_bills (id),
    payment_id uuid REFERENCES public.payables_payments (id),
    credit_id uuid REFERENCES public.payables_credits (id),
    reverses_id uuid REFERENCES public.payables_ledger (id),
    note text NOT NULL DEFAULT '',
    by_user uuid,
    CONSTRAINT payables_ledger_sign CHECK (
        CASE kind
            WHEN 'bill' THEN amount > 0 AND bill_id IS NOT NULL AND payment_id IS NULL
                AND credit_id IS NULL
            WHEN 'payment' THEN amount < 0 AND bill_id IS NOT NULL AND payment_id IS NOT NULL
            WHEN 'credit' THEN amount < 0 AND credit_id IS NOT NULL AND bill_id IS NULL
            WHEN 'credit_applied' THEN credit_id IS NOT NULL AND (
                (bill_id IS NULL AND amount > 0) OR (bill_id IS NOT NULL AND amount < 0))
            ELSE true
        END
    ),
    CONSTRAINT payables_ledger_reversal CHECK ((kind = 'reversal') = (reverses_id IS NOT NULL))
);
CREATE UNIQUE INDEX payables_ledger_reversed_once
    ON public.payables_ledger (reverses_id) WHERE reverses_id IS NOT NULL;
CREATE INDEX payables_ledger_vendor_idx ON public.payables_ledger (tenant_id, vendor_id, seq);
CREATE INDEX payables_ledger_bill_idx ON public.payables_ledger (tenant_id, bill_id, seq);
CREATE INDEX payables_ledger_credit_idx ON public.payables_ledger (tenant_id, credit_id, seq);
CREATE INDEX payables_ledger_posting_idx ON public.payables_ledger (posting_id);

CREATE TABLE public.payables_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    record_kind text NOT NULL
        CONSTRAINT payables_history_kind CHECK (record_kind IN ('purchase_order', 'bill')),
    record_id uuid NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    from_status text,
    to_status text NOT NULL,
    at timestamptz NOT NULL,
    origin text NOT NULL CONSTRAINT payables_history_origin CHECK (origin IN ('person', 'system')),
    by_user uuid,
    reason text NOT NULL DEFAULT ''
);
CREATE INDEX payables_history_idx
    ON public.payables_history (tenant_id, record_kind, record_id, at, seq);

CREATE TABLE public.payables_counters (
    tenant_id uuid NOT NULL,
    series text NOT NULL,
    next_value bigint NOT NULL CONSTRAINT payables_counters_next CHECK (next_value >= 1),
    CONSTRAINT payables_counters_pkey PRIMARY KEY (tenant_id, series)
);

CREATE TABLE public.payables_settings (
    tenant_id uuid PRIMARY KEY,
    currency text NOT NULL CONSTRAINT payables_settings_currency CHECK (currency {_CURRENCY}),
    approval_limits jsonb NOT NULL,
    same_person_limit bigint NOT NULL
        CONSTRAINT payables_settings_same_person CHECK (same_person_limit >= 0),
    quantity_tolerance_percent integer NOT NULL
        CONSTRAINT payables_settings_quantity CHECK (quantity_tolerance_percent BETWEEN 0 AND 100),
    price_tolerance_percent integer NOT NULL
        CONSTRAINT payables_settings_price CHECK (price_tolerance_percent BETWEEN 0 AND 100),
    price_tolerance_amount bigint NOT NULL
        CONSTRAINT payables_settings_price_amount CHECK (price_tolerance_amount >= 0),
    alerts boolean NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

CREATE FUNCTION public.payables_kept() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'this record cannot be changed' USING ERRCODE = 'restrict_violation';
END;
$$;
CREATE TRIGGER payables_ledger_kept
    BEFORE UPDATE OR DELETE ON public.payables_ledger
    FOR EACH ROW EXECUTE FUNCTION public.payables_kept();
CREATE TRIGGER payables_history_kept
    BEFORE UPDATE OR DELETE ON public.payables_history
    FOR EACH ROW EXECUTE FUNCTION public.payables_kept();

CREATE FUNCTION public.payables_ledger_reversal_matches() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    original public.payables_ledger;
BEGIN
    IF NEW.kind <> 'reversal' THEN
        RETURN NEW;
    END IF;
    SELECT * INTO original FROM public.payables_ledger WHERE id = NEW.reverses_id;
    IF original.kind = 'reversal' OR original.amount <> -NEW.amount
        OR original.vendor_id <> NEW.vendor_id OR original.currency <> NEW.currency
        OR original.bill_id IS DISTINCT FROM NEW.bill_id
        OR original.payment_id IS DISTINCT FROM NEW.payment_id
        OR original.credit_id IS DISTINCT FROM NEW.credit_id THEN
        RAISE EXCEPTION 'a reversal is the exact opposite of the row it reverses'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER payables_ledger_reversal_matches
    BEFORE INSERT ON public.payables_ledger
    FOR EACH ROW EXECUTE FUNCTION public.payables_ledger_reversal_matches();

CREATE FUNCTION public.payables_ledger_transfer_balances() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.kind = 'credit_applied' AND (
        SELECT sum(amount) FROM public.payables_ledger
        WHERE posting_id = NEW.posting_id AND kind = 'credit_applied'
    ) <> 0 THEN
        RAISE EXCEPTION 'applying a credit moves money and never makes it: its rows sum to zero'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$;
CREATE CONSTRAINT TRIGGER payables_ledger_transfer_balances
    AFTER INSERT ON public.payables_ledger
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION public.payables_ledger_transfer_balances();

ALTER TABLE public.workqueue_items DROP CONSTRAINT workqueue_items_source;
ALTER TABLE public.workqueue_items ADD CONSTRAINT workqueue_items_source
    CHECK (source IN ('person', 'intake', 'orders', 'scheduling', 'inventory', 'billing',
                      'resupply', 'compliance', 'crm', 'payables', 'legacy'));
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
