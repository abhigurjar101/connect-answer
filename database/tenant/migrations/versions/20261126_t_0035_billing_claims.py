"""Billing charges and claims (wave 4, step 2): charges from a delivered order, rentals,
claims with their lines and history, the ledger, the claim number series and the settings.

New tables, nothing renamed:

- `billing_charges`: what one order item costs for one service period (by id, no key into
  orders): a purchase once, a rental once per rental month (the database holds it), with
  the price, the schedule, version and line that priced it, and who it is billed to first.
- `billing_rentals`: a rental item followed month by month, to its cap or its end.
- `billing_claims`: one claim to one payer: the policy and level, the billing branch's name
  and NPI, the prescriber, the diagnoses (sealed), the total, the status, the claim it
  corrects or voids, the primary claim a secondary one follows, the scrub's findings.
- `billing_claim_lines`: the charges a claim bills: code, modifiers, units, service dates,
  rental month, amount, authorization and diagnosis pointers.
- `billing_claim_history`: every status move. Only added.
- `billing_ledger`: every posting of money. Only added: a trigger refuses changing or
  removing a row. The database also refuses a row whose sign does not fit its kind, a
  transfer whose rows do not sum to zero, and a reversal that is not the exact opposite of
  the row it reverses (and a row reversed twice).
- `billing_counters`: the claim number series.
- `billing_settings`: the rental cap and the client's scrub settings.

`workqueue_items` may now be raised by billing (`source` "billing").

Revision ID: t_0035
Revises: t_0034
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0035"
down_revision: str | None = "t_0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUSES = (
    "('draft', 'ready', 'submitted', 'accepted', 'rejected', 'paid', 'partly_paid',"
    " 'denied', 'appealed', 'closed', 'void', 'corrected')"
)
_KINDS = (
    "('charge', 'bill', 'unbill', 'patient_share', 'to_secondary', 'payer_payment',"
    " 'contractual', 'write_off', 'takeback', 'patient_payment', 'refund', 'reversal')"
)
_SOURCE = "CHECK (source IN ('person', 'intake', 'legacy'))"

_SQL = f"""
CREATE TABLE public.billing_charges (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    order_item_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    code text NOT NULL,
    modifiers text[] NOT NULL DEFAULT '{{}}'
        CONSTRAINT billing_charges_modifiers CHECK (cardinality(modifiers) <= 4),
    price_type text NOT NULL DEFAULT '',
    units integer NOT NULL CONSTRAINT billing_charges_units CHECK (units > 0),
    rental_month integer CONSTRAINT billing_charges_month CHECK (rental_month BETWEEN 1 AND 99),
    service_from date NOT NULL,
    service_to date NOT NULL,
    amount_cents bigint NOT NULL CONSTRAINT billing_charges_amount CHECK (amount_cents >= 0),
    allowed_cents bigint CONSTRAINT billing_charges_allowed CHECK (allowed_cents >= 0),
    currency text NOT NULL DEFAULT 'USD'
        CONSTRAINT billing_charges_currency CHECK (currency ~ '^[A-Z]{{3}}$'),
    party text NOT NULL CONSTRAINT billing_charges_party CHECK (party IN ('insurance', 'patient')),
    status text NOT NULL
        CONSTRAINT billing_charges_status CHECK (status IN ('open', 'billed', 'void')),
    authorization_required boolean,
    max_units integer NOT NULL DEFAULT 0,
    schedule_id uuid REFERENCES public.billing_fee_schedules (id),
    version_id uuid REFERENCES public.billing_fee_versions (id),
    line_id uuid REFERENCES public.billing_fee_lines (id),
    price_reason text NOT NULL DEFAULT '',
    void_reason text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    by_user uuid,
    by_module text NOT NULL DEFAULT '',
    source text NOT NULL DEFAULT 'person' CONSTRAINT billing_charges_source {_SOURCE},
    legacy_id text,
    CONSTRAINT billing_charges_once UNIQUE NULLS NOT DISTINCT (tenant_id, order_item_id, rental_month),
    CONSTRAINT billing_charges_days CHECK (service_from <= service_to),
    CONSTRAINT billing_charges_voided CHECK (status <> 'void' OR void_reason <> '')
);
CREATE INDEX billing_charges_order_idx ON public.billing_charges (tenant_id, order_id, status);
CREATE INDEX billing_charges_contact_idx ON public.billing_charges (tenant_id, contact_id);

CREATE TABLE public.billing_rentals (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    order_item_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    code text NOT NULL,
    starts_on date NOT NULL,
    cap_months integer NOT NULL CONSTRAINT billing_rentals_cap CHECK (cap_months BETWEEN 0 AND 99),
    months_charged integer NOT NULL DEFAULT 0
        CONSTRAINT billing_rentals_months CHECK (months_charged >= 0),
    status text NOT NULL
        CONSTRAINT billing_rentals_status CHECK (status IN ('active', 'capped', 'ended')),
    ends_on date,
    end_reason text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT billing_rentals_once UNIQUE (tenant_id, order_item_id),
    CONSTRAINT billing_rentals_under_cap CHECK (cap_months = 0 OR months_charged <= cap_months),
    CONSTRAINT billing_rentals_ended CHECK ((status = 'ended') = (ends_on IS NOT NULL))
);
CREATE INDEX billing_rentals_status_idx ON public.billing_rentals (tenant_id, status);

CREATE TABLE public.billing_claims (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    number text NOT NULL,
    contact_id uuid NOT NULL,
    order_id uuid NOT NULL,
    status text NOT NULL CONSTRAINT billing_claims_status CHECK (status IN {_STATUSES}),
    level text NOT NULL CONSTRAINT billing_claims_level CHECK (level IN ('P', 'S', 'T', 'W')),
    payer_id text NOT NULL DEFAULT '',
    policy_id uuid,
    frequency text NOT NULL
        CONSTRAINT billing_claims_frequency CHECK (frequency IN ('original', 'corrected', 'void')),
    billing_branch_id uuid,
    billing_name text NOT NULL DEFAULT '',
    billing_npi text NOT NULL DEFAULT '',
    prescriber_name text NOT NULL DEFAULT '',
    prescriber_npi text NOT NULL DEFAULT '',
    diagnoses_sealed bytea,
    total_cents bigint NOT NULL CONSTRAINT billing_claims_total CHECK (total_cents >= 0),
    currency text NOT NULL DEFAULT 'USD'
        CONSTRAINT billing_claims_currency CHECK (currency ~ '^[A-Z]{{3}}$'),
    original_claim_id uuid REFERENCES public.billing_claims (id),
    primary_claim_id uuid REFERENCES public.billing_claims (id),
    status_changed_at timestamptz,
    submitted_at timestamptz,
    submitted_how text
        CONSTRAINT billing_claims_how CHECK (submitted_how IN ('electronic', 'paper', 'portal')),
    submitted_by uuid,
    queued_at timestamptz,
    payer_claim_number text NOT NULL DEFAULT '',
    scrubbed_at timestamptz,
    findings jsonb NOT NULL DEFAULT '[]',
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    by_module text NOT NULL DEFAULT '',
    source text NOT NULL DEFAULT 'person' CONSTRAINT billing_claims_source {_SOURCE},
    legacy_id text,
    CONSTRAINT billing_claims_number_unique UNIQUE (tenant_id, number),
    CONSTRAINT billing_claims_original
        CHECK ((frequency = 'original') = (original_claim_id IS NULL))
);
CREATE INDEX billing_claims_status_idx ON public.billing_claims (tenant_id, status, created_at);
CREATE INDEX billing_claims_order_idx ON public.billing_claims (tenant_id, order_id);
CREATE INDEX billing_claims_contact_idx ON public.billing_claims (tenant_id, contact_id);

CREATE TABLE public.billing_claim_lines (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    claim_id uuid NOT NULL REFERENCES public.billing_claims (id),
    number integer NOT NULL CONSTRAINT billing_claim_lines_number CHECK (number >= 1),
    charge_id uuid NOT NULL REFERENCES public.billing_charges (id),
    code text NOT NULL,
    modifiers text[] NOT NULL DEFAULT '{{}}'
        CONSTRAINT billing_claim_lines_modifiers CHECK (cardinality(modifiers) <= 4),
    units integer NOT NULL CONSTRAINT billing_claim_lines_units CHECK (units > 0),
    service_from date NOT NULL,
    service_to date NOT NULL,
    rental_month integer,
    amount_cents bigint NOT NULL CONSTRAINT billing_claim_lines_amount CHECK (amount_cents >= 0),
    authorization_id uuid,
    authorization_number text NOT NULL DEFAULT '',
    diagnosis_pointers integer[] NOT NULL DEFAULT '{{}}'
        CONSTRAINT billing_claim_lines_pointers CHECK (cardinality(diagnosis_pointers) <= 4),
    units_used boolean NOT NULL DEFAULT false,
    CONSTRAINT billing_claim_lines_unique UNIQUE (claim_id, number),
    CONSTRAINT billing_claim_lines_days CHECK (service_from <= service_to)
);
CREATE INDEX billing_claim_lines_charge_idx ON public.billing_claim_lines (tenant_id, charge_id);

CREATE TABLE public.billing_claim_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    claim_id uuid NOT NULL REFERENCES public.billing_claims (id),
    seq bigint GENERATED ALWAYS AS IDENTITY,
    from_status text CONSTRAINT billing_claim_history_from CHECK (from_status IN {_STATUSES}),
    to_status text NOT NULL CONSTRAINT billing_claim_history_to CHECK (to_status IN {_STATUSES}),
    at timestamptz NOT NULL,
    by_user uuid,
    by_module text NOT NULL DEFAULT '',
    reason text NOT NULL DEFAULT ''
);
CREATE INDEX billing_claim_history_claim_idx
    ON public.billing_claim_history (tenant_id, claim_id, seq);
CREATE TRIGGER billing_claim_history_kept
    BEFORE UPDATE OR DELETE ON public.billing_claim_history
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();

CREATE TABLE public.billing_ledger (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    posting_id uuid NOT NULL,
    at timestamptz NOT NULL,
    kind text NOT NULL CONSTRAINT billing_ledger_kind CHECK (kind IN {_KINDS}),
    party text NOT NULL CONSTRAINT billing_ledger_party CHECK (party IN ('insurance', 'patient')),
    contact_id uuid NOT NULL,
    charge_id uuid NOT NULL REFERENCES public.billing_charges (id),
    claim_id uuid REFERENCES public.billing_claims (id),
    claim_line_id uuid REFERENCES public.billing_claim_lines (id),
    amount_cents bigint NOT NULL CONSTRAINT billing_ledger_amount CHECK (amount_cents <> 0),
    currency text NOT NULL DEFAULT 'USD'
        CONSTRAINT billing_ledger_currency CHECK (currency ~ '^[A-Z]{{3}}$'),
    reverses_id uuid REFERENCES public.billing_ledger (id),
    remittance_id uuid,
    remittance_line_id uuid,
    payment_id uuid,
    refund_id uuid,
    group_code text NOT NULL DEFAULT '',
    reason_code text NOT NULL DEFAULT '',
    note text NOT NULL DEFAULT '',
    by_user uuid,
    by_module text NOT NULL DEFAULT '',
    CONSTRAINT billing_ledger_patient_side CHECK (party = 'insurance' OR claim_id IS NULL),
    CONSTRAINT billing_ledger_sign CHECK (
        CASE kind
            WHEN 'charge' THEN amount_cents > 0
            WHEN 'payer_payment' THEN amount_cents < 0 AND claim_id IS NOT NULL
            WHEN 'contractual' THEN amount_cents < 0 AND claim_id IS NOT NULL
            WHEN 'write_off' THEN amount_cents < 0
            WHEN 'patient_payment' THEN amount_cents < 0 AND party = 'patient'
            WHEN 'takeback' THEN amount_cents > 0 AND claim_id IS NOT NULL
            WHEN 'refund' THEN amount_cents > 0 AND party = 'patient'
            ELSE true
        END
    ),
    CONSTRAINT billing_ledger_reversal CHECK ((kind = 'reversal') = (reverses_id IS NOT NULL))
);
CREATE UNIQUE INDEX billing_ledger_reversed_once
    ON public.billing_ledger (reverses_id) WHERE reverses_id IS NOT NULL;
CREATE INDEX billing_ledger_claim_idx ON public.billing_ledger (tenant_id, claim_id, seq);
CREATE INDEX billing_ledger_charge_idx ON public.billing_ledger (tenant_id, charge_id, seq);
CREATE INDEX billing_ledger_posting_idx ON public.billing_ledger (posting_id);
CREATE TRIGGER billing_ledger_kept
    BEFORE UPDATE OR DELETE ON public.billing_ledger
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();

CREATE FUNCTION public.billing_ledger_reversal_matches() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    original public.billing_ledger;
BEGIN
    IF NEW.kind <> 'reversal' THEN
        RETURN NEW;
    END IF;
    SELECT * INTO original FROM public.billing_ledger WHERE id = NEW.reverses_id;
    IF original.kind = 'reversal' OR original.amount_cents <> -NEW.amount_cents
        OR original.charge_id <> NEW.charge_id OR original.party <> NEW.party
        OR original.claim_id IS DISTINCT FROM NEW.claim_id THEN
        RAISE EXCEPTION 'a reversal is the exact opposite of the row it reverses'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER billing_ledger_reversal_matches
    BEFORE INSERT ON public.billing_ledger
    FOR EACH ROW EXECUTE FUNCTION public.billing_ledger_reversal_matches();

CREATE FUNCTION public.billing_ledger_transfer_balances() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.kind IN ('bill', 'unbill', 'patient_share', 'to_secondary') AND (
        SELECT sum(amount_cents) FROM public.billing_ledger
        WHERE posting_id = NEW.posting_id
          AND kind IN ('bill', 'unbill', 'patient_share', 'to_secondary')
    ) <> 0 THEN
        RAISE EXCEPTION 'a transfer moves money and never makes it: its rows sum to zero'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$;
CREATE CONSTRAINT TRIGGER billing_ledger_transfer_balances
    AFTER INSERT ON public.billing_ledger
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION public.billing_ledger_transfer_balances();

CREATE TABLE public.billing_counters (
    tenant_id uuid NOT NULL,
    series text NOT NULL,
    next_value bigint NOT NULL CONSTRAINT billing_counters_next CHECK (next_value >= 1),
    CONSTRAINT billing_counters_pkey PRIMARY KEY (tenant_id, series)
);

CREATE TABLE public.billing_settings (
    tenant_id uuid PRIMARY KEY,
    rental_cap_months integer NOT NULL DEFAULT 13
        CONSTRAINT billing_settings_cap CHECK (rental_cap_months BETWEEN 0 AND 99),
    scrub jsonb NOT NULL DEFAULT '{{}}',
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

ALTER TABLE public.workqueue_items DROP CONSTRAINT workqueue_items_source;
ALTER TABLE public.workqueue_items ADD CONSTRAINT workqueue_items_source
    CHECK (source IN ('person', 'intake', 'orders', 'scheduling', 'inventory', 'billing',
                      'legacy'));
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
