"""Billing parity: working claims, paper claim forms, balance tools and statements.

New tables, all named for the module, in the client's own database:

- `billing_claim_holds`: a hold on a claim (manual, span-date, unassigned, statement,
  reprint) with its reason and release. One open hold of a kind per claim; a span-date
  hold has its day, no other kind does.
- `billing_claim_notes` and `billing_claim_note_comments`: notes on a claim, open or
  closed, with a follow-up day, and their comments (only added).
- `billing_appeals`: an appeal or an audit of a claim, its level, status, due day, the
  lines disputed and how it ended.
- `billing_claim_assignments`: who works a claim (one per claim).
- `billing_writeoff_batches` and `billing_writeoff_items`: write-offs proposed by one
  person and decided by another; the database refuses the same person deciding.
- `billing_claim_prints`: every CMS-1500 or UB-04 print of a claim (only added).
- `billing_payer_forms`: which paper form a payer takes, and its UB-04 type of bill.
- `billing_work_settings`: the write-off list's small balance and age, print offsets, and
  balance reminders (off until a person turns them on).
- `billing_provider_adjustments`: an 835 PLB amount kept with its remittance (only added).
- `billing_statement_cycles`, `billing_statement_runs`, `billing_statement_details`,
  `billing_statement_prints`: statement cycles with their message and disclaimer, each
  run (one per cycle and day), each statement's aging, and every print.
- `billing_facility_invoices`, `billing_facility_invoice_lines`,
  `billing_facility_payments`: a facility billed instead of the patient or payer, and
  what it paid (each payment only added, once per reference).
- `billing_balance_reminders`: each balance reminder, once per statement and day.

`billing_ledger` takes four new kinds, all moving money and never making it: `transfer`
(a balance moved by hand between a claim and the patient), `credit_applied` (a patient's
credit applied to a later charge), `to_facility` (a balance moved to or back from a
facility), and `facility_payment`; and a new side, `facility`. A transfer's rows still sum
to zero (the trigger now counts the new kinds).

Forward-only.

Revision ID: t_0071
Revises: t_0070
Create Date: 2026-12-02
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0071"
down_revision: str | None = "t_0070"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS = (
    "('charge', 'bill', 'unbill', 'patient_share', 'to_secondary', 'payer_payment',"
    " 'contractual', 'write_off', 'takeback', 'patient_payment', 'refund', 'reversal',"
    " 'transfer', 'credit_applied', 'to_facility', 'facility_payment')"
)
_TRANSFERS = "('bill', 'unbill', 'patient_share', 'to_secondary', 'transfer', 'credit_applied', 'to_facility')"

_SQL = f"""
ALTER TABLE public.billing_ledger DROP CONSTRAINT billing_ledger_kind;
ALTER TABLE public.billing_ledger ADD CONSTRAINT billing_ledger_kind CHECK (kind IN {_KINDS});
ALTER TABLE public.billing_ledger DROP CONSTRAINT billing_ledger_party;
ALTER TABLE public.billing_ledger ADD CONSTRAINT billing_ledger_party
    CHECK (party IN ('insurance', 'patient', 'facility'));
ALTER TABLE public.billing_ledger DROP CONSTRAINT billing_ledger_sign;
ALTER TABLE public.billing_ledger ADD CONSTRAINT billing_ledger_sign CHECK (
    CASE kind
        WHEN 'charge' THEN amount_cents > 0
        WHEN 'payer_payment' THEN amount_cents < 0 AND claim_id IS NOT NULL
        WHEN 'contractual' THEN amount_cents < 0 AND claim_id IS NOT NULL
        WHEN 'write_off' THEN amount_cents < 0
        WHEN 'patient_payment' THEN amount_cents < 0 AND party = 'patient'
        WHEN 'takeback' THEN amount_cents > 0 AND claim_id IS NOT NULL
        WHEN 'refund' THEN amount_cents > 0 AND party = 'patient'
        WHEN 'transfer' THEN party IN ('insurance', 'patient')
        WHEN 'credit_applied' THEN party = 'patient' AND payment_id IS NOT NULL
        WHEN 'to_facility' THEN claim_id IS NULL
        WHEN 'facility_payment' THEN amount_cents < 0 AND party = 'facility'
        ELSE true
    END
);

CREATE OR REPLACE FUNCTION public.billing_ledger_transfer_balances() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.kind IN {_TRANSFERS} AND (
        SELECT sum(amount_cents) FROM public.billing_ledger
        WHERE posting_id = NEW.posting_id
          AND kind IN {_TRANSFERS}
    ) <> 0 THEN
        RAISE EXCEPTION 'a transfer moves money and never makes it: its rows sum to zero'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$;

CREATE TABLE public.billing_claim_holds (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    claim_id uuid NOT NULL REFERENCES public.billing_claims (id),
    kind text NOT NULL CONSTRAINT billing_claim_holds_kind
        CHECK (kind IN ('manual', 'span_date', 'unassigned', 'statement', 'reprint')),
    reason text NOT NULL DEFAULT '',
    placed_at timestamptz NOT NULL,
    placed_by uuid,
    by_module text NOT NULL DEFAULT '',
    until date,
    released_at timestamptz,
    released_by uuid,
    release_reason text NOT NULL DEFAULT '',
    CONSTRAINT billing_claim_holds_until CHECK ((kind = 'span_date') = (until IS NOT NULL)),
    CONSTRAINT billing_claim_holds_manual CHECK (kind <> 'manual' OR reason <> '')
);
CREATE UNIQUE INDEX billing_claim_holds_open_once
    ON public.billing_claim_holds (claim_id, kind) WHERE released_at IS NULL;
CREATE INDEX billing_claim_holds_claim_idx ON public.billing_claim_holds (tenant_id, claim_id);

CREATE TABLE public.billing_claim_notes (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    claim_id uuid NOT NULL REFERENCES public.billing_claims (id),
    text text NOT NULL CONSTRAINT billing_claim_notes_text CHECK (text <> ''),
    status text NOT NULL CONSTRAINT billing_claim_notes_status CHECK (status IN ('open', 'closed')),
    created_at timestamptz NOT NULL,
    created_by uuid,
    by_module text NOT NULL DEFAULT '',
    follow_up_on date,
    closed_at timestamptz,
    closed_by uuid,
    CONSTRAINT billing_claim_notes_closed CHECK ((status = 'closed') = (closed_at IS NOT NULL))
);
CREATE INDEX billing_claim_notes_claim_idx ON public.billing_claim_notes (tenant_id, claim_id);
CREATE INDEX billing_claim_notes_follow_up_idx ON public.billing_claim_notes (tenant_id, follow_up_on)
    WHERE status = 'open';

CREATE TABLE public.billing_claim_note_comments (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    note_id uuid NOT NULL REFERENCES public.billing_claim_notes (id),
    seq bigint GENERATED ALWAYS AS IDENTITY,
    text text NOT NULL CONSTRAINT billing_claim_note_comments_text CHECK (text <> ''),
    at timestamptz NOT NULL,
    by_user uuid
);
CREATE INDEX billing_claim_note_comments_note_idx ON public.billing_claim_note_comments (note_id, seq);
CREATE TRIGGER billing_claim_note_comments_kept
    BEFORE UPDATE OR DELETE ON public.billing_claim_note_comments
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();

CREATE TABLE public.billing_appeals (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    claim_id uuid NOT NULL REFERENCES public.billing_claims (id),
    kind text NOT NULL CONSTRAINT billing_appeals_kind CHECK (kind IN ('appeal', 'audit')),
    level integer NOT NULL CONSTRAINT billing_appeals_level CHECK (level BETWEEN 1 AND 5),
    status text NOT NULL CONSTRAINT billing_appeals_status
        CHECK (status IN ('open', 'sent', 'won', 'partly_won', 'lost', 'withdrawn')),
    reason text NOT NULL,
    opened_on date NOT NULL,
    due_on date,
    sent_on date,
    decided_on date,
    outcome text NOT NULL DEFAULT '',
    recovered_cents bigint NOT NULL DEFAULT 0
        CONSTRAINT billing_appeals_recovered CHECK (recovered_cents >= 0),
    reference text NOT NULL DEFAULT '',
    items jsonb NOT NULL DEFAULT '[]',
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    updated_by uuid
);
CREATE INDEX billing_appeals_claim_idx ON public.billing_appeals (tenant_id, claim_id);

CREATE TABLE public.billing_claim_assignments (
    claim_id uuid PRIMARY KEY REFERENCES public.billing_claims (id),
    tenant_id uuid NOT NULL,
    assigned_to uuid NOT NULL,
    assigned_at timestamptz NOT NULL,
    assigned_by uuid
);
CREATE INDEX billing_claim_assignments_to_idx
    ON public.billing_claim_assignments (tenant_id, assigned_to);

CREATE TABLE public.billing_writeoff_batches (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    number text NOT NULL,
    status text NOT NULL CONSTRAINT billing_writeoff_batches_status
        CHECK (status IN ('proposed', 'approved', 'refused')),
    reason text NOT NULL CONSTRAINT billing_writeoff_batches_reason CHECK (reason <> ''),
    proposed_at timestamptz NOT NULL,
    proposed_by uuid NOT NULL,
    decided_at timestamptz,
    decided_by uuid,
    decision_note text NOT NULL DEFAULT '',
    currency text NOT NULL DEFAULT 'USD',
    CONSTRAINT billing_writeoff_batches_number_unique UNIQUE (tenant_id, number),
    CONSTRAINT billing_writeoff_batches_two_people
        CHECK (decided_by IS NULL OR decided_by <> proposed_by),
    CONSTRAINT billing_writeoff_batches_decided
        CHECK ((status = 'proposed') = (decided_at IS NULL))
);

CREATE TABLE public.billing_writeoff_items (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    batch_id uuid NOT NULL REFERENCES public.billing_writeoff_batches (id),
    number integer NOT NULL,
    contact_id uuid NOT NULL,
    claim_id uuid REFERENCES public.billing_claims (id),
    charge_id uuid REFERENCES public.billing_charges (id),
    amount_cents bigint NOT NULL CONSTRAINT billing_writeoff_items_amount CHECK (amount_cents > 0),
    posted_cents bigint NOT NULL DEFAULT 0,
    message text NOT NULL DEFAULT '',
    CONSTRAINT billing_writeoff_items_one CHECK ((claim_id IS NULL) <> (charge_id IS NULL)),
    CONSTRAINT billing_writeoff_items_posted
        CHECK (posted_cents >= 0 AND posted_cents <= amount_cents),
    CONSTRAINT billing_writeoff_items_unique UNIQUE (batch_id, number)
);

CREATE TABLE public.billing_claim_prints (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    claim_id uuid NOT NULL REFERENCES public.billing_claims (id),
    form text NOT NULL CONSTRAINT billing_claim_prints_form CHECK (form IN ('cms1500', 'ub04')),
    number integer NOT NULL CONSTRAINT billing_claim_prints_number CHECK (number >= 1),
    printed_at timestamptz NOT NULL,
    data_only boolean NOT NULL,
    pages integer NOT NULL CONSTRAINT billing_claim_prints_pages CHECK (pages >= 1),
    printed_by uuid,
    document_id uuid,
    reason text NOT NULL DEFAULT '',
    CONSTRAINT billing_claim_prints_unique UNIQUE (claim_id, number),
    CONSTRAINT billing_claim_prints_again CHECK (number = 1 OR reason <> '')
);
CREATE TRIGGER billing_claim_prints_kept
    BEFORE UPDATE OR DELETE ON public.billing_claim_prints
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();

CREATE TABLE public.billing_payer_forms (
    tenant_id uuid NOT NULL,
    payer_id text NOT NULL CONSTRAINT billing_payer_forms_payer CHECK (payer_id <> ''),
    form text NOT NULL CONSTRAINT billing_payer_forms_form CHECK (form IN ('cms1500', 'ub04')),
    type_of_bill text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT billing_payer_forms_pkey PRIMARY KEY (tenant_id, payer_id),
    CONSTRAINT billing_payer_forms_bill
        CHECK (form <> 'ub04' OR type_of_bill ~ '^[0-9]{{4}}$')
);

CREATE TABLE public.billing_work_settings (
    tenant_id uuid PRIMARY KEY,
    small_balance_cents bigint NOT NULL DEFAULT 1000
        CONSTRAINT billing_work_settings_small CHECK (small_balance_cents BETWEEN 0 AND 100000),
    small_balance_days integer NOT NULL DEFAULT 90
        CONSTRAINT billing_work_settings_days CHECK (small_balance_days BETWEEN 0 AND 3650),
    print_offset_x integer NOT NULL DEFAULT 0
        CONSTRAINT billing_work_settings_x CHECK (print_offset_x BETWEEN -72 AND 72),
    print_offset_y integer NOT NULL DEFAULT 0
        CONSTRAINT billing_work_settings_y CHECK (print_offset_y BETWEEN -72 AND 72),
    reminders_on boolean NOT NULL DEFAULT false,
    reminder_days integer[] NOT NULL DEFAULT '{{15,30}}',
    reminder_minimum_cents bigint NOT NULL DEFAULT 500,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

CREATE TABLE public.billing_provider_adjustments (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    remittance_id uuid NOT NULL REFERENCES public.billing_remittances (id),
    seq bigint GENERATED ALWAYS AS IDENTITY,
    code text NOT NULL CONSTRAINT billing_provider_adjustments_code CHECK (code ~ '^[A-Z0-9]{{1,2}}$'),
    amount_cents bigint NOT NULL CONSTRAINT billing_provider_adjustments_amount CHECK (amount_cents <> 0),
    reference text NOT NULL DEFAULT '',
    note text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    by_user uuid
);
CREATE INDEX billing_provider_adjustments_remittance_idx
    ON public.billing_provider_adjustments (remittance_id, seq);
CREATE TRIGGER billing_provider_adjustments_kept
    BEFORE UPDATE OR DELETE ON public.billing_provider_adjustments
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();

CREATE TABLE public.billing_statement_cycles (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL CONSTRAINT billing_statement_cycles_name CHECK (name <> ''),
    day_of_month integer NOT NULL CONSTRAINT billing_statement_cycles_day CHECK (day_of_month BETWEEN 1 AND 28),
    minimum_cents bigint NOT NULL CONSTRAINT billing_statement_cycles_minimum CHECK (minimum_cents >= 0),
    max_statements integer NOT NULL CONSTRAINT billing_statement_cycles_max CHECK (max_statements BETWEEN 0 AND 24),
    due_in_days integer NOT NULL CONSTRAINT billing_statement_cycles_due CHECK (due_in_days BETWEEN 0 AND 120),
    message text NOT NULL DEFAULT '',
    disclaimer text NOT NULL DEFAULT '',
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

CREATE TABLE public.billing_statement_runs (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    cycle_id uuid NOT NULL REFERENCES public.billing_statement_cycles (id),
    run_on date NOT NULL,
    status text NOT NULL CONSTRAINT billing_statement_runs_status CHECK (status IN ('prepared', 'sent')),
    created_at timestamptz NOT NULL,
    statements integer NOT NULL DEFAULT 0,
    total_cents bigint NOT NULL DEFAULT 0,
    skipped integer NOT NULL DEFAULT 0,
    prepared_by uuid,
    by_module text NOT NULL DEFAULT '',
    sent_at timestamptz,
    sent_by uuid,
    emailed integer NOT NULL DEFAULT 0,
    print_document_id uuid,
    CONSTRAINT billing_statement_runs_once UNIQUE (cycle_id, run_on),
    CONSTRAINT billing_statement_runs_sent CHECK ((status = 'sent') = (sent_at IS NOT NULL))
);

CREATE TABLE public.billing_statement_details (
    invoice_id uuid PRIMARY KEY REFERENCES public.billing_patient_invoices (id),
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    aging bigint[] NOT NULL CONSTRAINT billing_statement_details_aging CHECK (cardinality(aging) = 5),
    sequence integer NOT NULL CONSTRAINT billing_statement_details_sequence CHECK (sequence >= 1),
    run_id uuid REFERENCES public.billing_statement_runs (id),
    cycle_id uuid REFERENCES public.billing_statement_cycles (id),
    message text NOT NULL DEFAULT '',
    disclaimer text NOT NULL DEFAULT '',
    insurance_cents bigint NOT NULL DEFAULT 0
);
CREATE INDEX billing_statement_details_contact_idx
    ON public.billing_statement_details (tenant_id, contact_id, cycle_id);
CREATE INDEX billing_statement_details_run_idx ON public.billing_statement_details (run_id);

CREATE TABLE public.billing_statement_prints (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    invoice_id uuid NOT NULL REFERENCES public.billing_patient_invoices (id),
    contact_id uuid NOT NULL,
    printed_at timestamptz NOT NULL,
    document_id uuid,
    printed_by uuid,
    run_id uuid REFERENCES public.billing_statement_runs (id)
);
CREATE INDEX billing_statement_prints_contact_idx
    ON public.billing_statement_prints (tenant_id, contact_id, printed_at);

CREATE TABLE public.billing_facility_invoices (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    number text NOT NULL,
    facility_id uuid NOT NULL,
    facility_name text NOT NULL,
    issued_on date NOT NULL,
    due_on date NOT NULL,
    status text NOT NULL CONSTRAINT billing_facility_invoices_status CHECK (status IN ('open', 'paid', 'void')),
    created_at timestamptz NOT NULL,
    currency text NOT NULL DEFAULT 'USD',
    document_id uuid,
    note text NOT NULL DEFAULT '',
    by_user uuid,
    void_reason text NOT NULL DEFAULT '',
    CONSTRAINT billing_facility_invoices_number_unique UNIQUE (tenant_id, number),
    CONSTRAINT billing_facility_invoices_due CHECK (issued_on <= due_on),
    CONSTRAINT billing_facility_invoices_voided CHECK (status <> 'void' OR void_reason <> '')
);
CREATE INDEX billing_facility_invoices_facility_idx
    ON public.billing_facility_invoices (tenant_id, facility_id);

CREATE TABLE public.billing_facility_invoice_lines (
    invoice_id uuid NOT NULL REFERENCES public.billing_facility_invoices (id),
    number integer NOT NULL,
    tenant_id uuid NOT NULL,
    charge_id uuid NOT NULL REFERENCES public.billing_charges (id),
    contact_id uuid NOT NULL,
    description text NOT NULL,
    amount_cents bigint NOT NULL CONSTRAINT billing_facility_invoice_lines_amount CHECK (amount_cents > 0),
    from_party text NOT NULL CONSTRAINT billing_facility_invoice_lines_from
        CHECK (from_party IN ('insurance', 'patient')),
    paid_cents bigint NOT NULL DEFAULT 0,
    CONSTRAINT billing_facility_invoice_lines_pkey PRIMARY KEY (invoice_id, number),
    CONSTRAINT billing_facility_invoice_lines_paid CHECK (paid_cents BETWEEN 0 AND amount_cents)
);

CREATE TABLE public.billing_facility_payments (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    invoice_id uuid NOT NULL REFERENCES public.billing_facility_invoices (id),
    amount_cents bigint NOT NULL CONSTRAINT billing_facility_payments_amount CHECK (amount_cents > 0),
    reference text NOT NULL CONSTRAINT billing_facility_payments_reference CHECK (reference <> ''),
    received_on date NOT NULL,
    created_at timestamptz NOT NULL,
    by_user uuid,
    CONSTRAINT billing_facility_payments_once UNIQUE (invoice_id, reference)
);
CREATE TRIGGER billing_facility_payments_kept
    BEFORE UPDATE OR DELETE ON public.billing_facility_payments
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();

CREATE TABLE public.billing_balance_reminders (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    invoice_id uuid NOT NULL REFERENCES public.billing_patient_invoices (id),
    contact_id uuid NOT NULL,
    day integer NOT NULL CONSTRAINT billing_balance_reminders_day CHECK (day BETWEEN 1 AND 365),
    status text NOT NULL CONSTRAINT billing_balance_reminders_status
        CHECK (status IN ('sent', 'blocked', 'no_address')),
    sent_at timestamptz NOT NULL,
    owed_cents bigint NOT NULL,
    message_id uuid,
    CONSTRAINT billing_balance_reminders_once UNIQUE (invoice_id, day)
);
CREATE INDEX billing_balance_reminders_contact_idx
    ON public.billing_balance_reminders (tenant_id, contact_id);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
