"""Billing patient payments (wave 4, step 4): payment requests (Intake's payments moved
here), payments, refunds, invoices and statements, and payment plans.

- `intake_payments` is now `billing_payment_requests`: `case_id` is `record_id`, with
  `record_type` (`intake_case` for every row Intake made); new `contact_id`, `currency`,
  `description`, `invoice_id`, `instalment_id`, `payment_id` and `by_user`. One request per
  Intake case, as before (the database holds it); the key into Intake's cases is dropped, as
  a request may now be on any record.
- `billing_payments` (new): a payment recorded from the provider's verified answer, or by a
  person for cash or a check; once per provider and reference; refunded never above paid.
- `billing_refunds` (new): each refund with its reason. Only added.
- `billing_patient_invoices`, `billing_patient_invoice_lines` (new): an invoice or a statement as issued.
- `billing_payment_plans`, `billing_plan_instalments` (new): a plan and its instalments.
- The ledger: a patient's payment kept on account, or a refund, names no charge (only the
  patient's side may); payments, refunds and deposits are referred to by key.

Revision ID: t_0037
Revises: t_0036
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0037"
down_revision: str | None = "t_0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_payments RENAME TO billing_payment_requests;
ALTER TABLE public.billing_payment_requests RENAME COLUMN case_id TO record_id;
ALTER TABLE public.billing_payment_requests ALTER COLUMN amount_cents TYPE bigint;
ALTER TABLE public.billing_payment_requests
    DROP CONSTRAINT intake_payments_case_fk,
    DROP CONSTRAINT intake_payments_once,
    DROP CONSTRAINT intake_payments_status;
ALTER TABLE public.billing_payment_requests
    ADD COLUMN record_type text NOT NULL DEFAULT 'intake_case',
    ADD COLUMN contact_id uuid,
    ADD COLUMN currency text NOT NULL DEFAULT 'USD'
        CONSTRAINT billing_payment_requests_currency CHECK (currency ~ '^[A-Z]{3}$'),
    ADD COLUMN description text NOT NULL DEFAULT '',
    ADD COLUMN invoice_id uuid,
    ADD COLUMN instalment_id uuid,
    ADD COLUMN payment_id uuid,
    ADD COLUMN by_user uuid,
    ADD CONSTRAINT billing_payment_requests_amount CHECK (amount_cents > 0),
    ADD CONSTRAINT billing_payment_requests_status
        CHECK (status IN ('pending', 'paid', 'failed', 'expired'));
CREATE UNIQUE INDEX billing_payment_requests_intake_once
    ON public.billing_payment_requests (tenant_id, record_id) WHERE record_type = 'intake_case';
CREATE INDEX billing_payment_requests_session_idx
    ON public.billing_payment_requests (tenant_id, session_id);
CREATE INDEX billing_payment_requests_contact_idx
    ON public.billing_payment_requests (tenant_id, contact_id);

CREATE TABLE public.billing_payments (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    amount_cents bigint NOT NULL CONSTRAINT billing_payments_amount CHECK (amount_cents > 0),
    refunded_cents bigint NOT NULL DEFAULT 0,
    currency text NOT NULL DEFAULT 'USD'
        CONSTRAINT billing_payments_currency CHECK (currency ~ '^[A-Z]{3}$'),
    method text NOT NULL
        CONSTRAINT billing_payments_method CHECK (method IN ('card', 'bank', 'cash', 'check', 'other')),
    source text NOT NULL CONSTRAINT billing_payments_source CHECK (source IN ('provider', 'manual')),
    provider text NOT NULL,
    provider_ref text NOT NULL CONSTRAINT billing_payments_reference CHECK (provider_ref <> ''),
    request_id uuid REFERENCES public.billing_payment_requests (id),
    deposit_id uuid REFERENCES public.billing_deposits (id),
    received_at timestamptz NOT NULL,
    by_user uuid,
    note text NOT NULL DEFAULT '',
    CONSTRAINT billing_payments_once UNIQUE (tenant_id, provider, provider_ref),
    CONSTRAINT billing_payments_refunded
        CHECK (refunded_cents >= 0 AND refunded_cents <= amount_cents)
);
CREATE INDEX billing_payments_contact_idx ON public.billing_payments (tenant_id, contact_id);
ALTER TABLE public.billing_payment_requests
    ADD CONSTRAINT billing_payment_requests_payment_fk
        FOREIGN KEY (payment_id) REFERENCES public.billing_payments (id);

CREATE TABLE public.billing_refunds (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    payment_id uuid NOT NULL REFERENCES public.billing_payments (id),
    amount_cents bigint NOT NULL CONSTRAINT billing_refunds_amount CHECK (amount_cents > 0),
    reason text NOT NULL CONSTRAINT billing_refunds_reason CHECK (reason <> ''),
    provider_ref text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    by_user uuid
);
CREATE TRIGGER billing_refunds_kept
    BEFORE UPDATE OR DELETE ON public.billing_refunds
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();

CREATE TABLE public.billing_patient_invoices (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    number text NOT NULL,
    contact_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT billing_patient_invoices_kind CHECK (kind IN ('invoice', 'statement')),
    issued_on date NOT NULL,
    due_on date NOT NULL,
    total_cents bigint NOT NULL CONSTRAINT billing_patient_invoices_total CHECK (total_cents >= 0),
    currency text NOT NULL DEFAULT 'USD',
    status text NOT NULL CONSTRAINT billing_patient_invoices_status CHECK (status IN ('open', 'paid', 'void')),
    document_id uuid,
    message_id uuid,
    created_at timestamptz NOT NULL,
    by_user uuid,
    CONSTRAINT billing_patient_invoices_number_unique UNIQUE (tenant_id, number),
    CONSTRAINT billing_patient_invoices_due CHECK (issued_on <= due_on)
);
CREATE INDEX billing_patient_invoices_contact_idx ON public.billing_patient_invoices (tenant_id, contact_id);

CREATE TABLE public.billing_patient_invoice_lines (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    invoice_id uuid NOT NULL REFERENCES public.billing_patient_invoices (id),
    number integer NOT NULL,
    description text NOT NULL,
    amount_cents bigint NOT NULL,
    charge_id uuid REFERENCES public.billing_charges (id),
    service_from date,
    CONSTRAINT billing_patient_invoice_lines_unique UNIQUE (invoice_id, number)
);
CREATE TRIGGER billing_patient_invoice_lines_kept
    BEFORE UPDATE OR DELETE ON public.billing_patient_invoice_lines
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();

CREATE TABLE public.billing_payment_plans (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    total_cents bigint NOT NULL CONSTRAINT billing_payment_plans_total CHECK (total_cents > 0),
    currency text NOT NULL DEFAULT 'USD',
    status text NOT NULL
        CONSTRAINT billing_payment_plans_status CHECK (status IN ('active', 'completed', 'cancelled')),
    cancel_reason text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    by_user uuid,
    CONSTRAINT billing_payment_plans_cancelled CHECK (status <> 'cancelled' OR cancel_reason <> '')
);
CREATE INDEX billing_payment_plans_contact_idx
    ON public.billing_payment_plans (tenant_id, contact_id, status);

CREATE TABLE public.billing_plan_instalments (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    plan_id uuid NOT NULL REFERENCES public.billing_payment_plans (id),
    number integer NOT NULL CONSTRAINT billing_plan_instalments_number CHECK (number >= 1),
    due_on date NOT NULL,
    amount_cents bigint NOT NULL CONSTRAINT billing_plan_instalments_amount CHECK (amount_cents > 0),
    status text NOT NULL CONSTRAINT billing_plan_instalments_status
        CHECK (status IN ('scheduled', 'due', 'paid', 'cancelled')),
    raised_at timestamptz,
    CONSTRAINT billing_plan_instalments_unique UNIQUE (plan_id, number)
);
CREATE INDEX billing_plan_instalments_due_idx
    ON public.billing_plan_instalments (tenant_id, status, due_on);
ALTER TABLE public.billing_payment_requests
    ADD CONSTRAINT billing_payment_requests_instalment_fk
        FOREIGN KEY (instalment_id) REFERENCES public.billing_plan_instalments (id),
    ADD CONSTRAINT billing_payment_requests_invoice_fk
        FOREIGN KEY (invoice_id) REFERENCES public.billing_patient_invoices (id);

ALTER TABLE public.billing_ledger
    ALTER COLUMN charge_id DROP NOT NULL,
    ADD CONSTRAINT billing_ledger_on_account
        CHECK (charge_id IS NOT NULL OR (party = 'patient' AND payment_id IS NOT NULL)),
    ADD CONSTRAINT billing_ledger_payment_fk
        FOREIGN KEY (payment_id) REFERENCES public.billing_payments (id),
    ADD CONSTRAINT billing_ledger_refund_fk
        FOREIGN KEY (refund_id) REFERENCES public.billing_refunds (id);
CREATE INDEX billing_ledger_payment_idx ON public.billing_ledger (tenant_id, payment_id)
    WHERE payment_id IS NOT NULL;

CREATE OR REPLACE FUNCTION public.billing_ledger_reversal_matches() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    original public.billing_ledger;
BEGIN
    IF NEW.kind <> 'reversal' THEN
        RETURN NEW;
    END IF;
    SELECT * INTO original FROM public.billing_ledger WHERE id = NEW.reverses_id;
    IF original.kind = 'reversal' OR original.amount_cents <> -NEW.amount_cents
        OR original.charge_id IS DISTINCT FROM NEW.charge_id OR original.party <> NEW.party
        OR original.claim_id IS DISTINCT FROM NEW.claim_id THEN
        RAISE EXCEPTION 'a reversal is the exact opposite of the row it reverses'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
