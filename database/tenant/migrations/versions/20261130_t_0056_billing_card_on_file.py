"""A card on file for patient payments (decision P22, changed 30 November 2026).

- `billing_saved_cards` (new): a card the payment provider keeps for a patient. The
  provider's token, the brand, the last four digits and the expiry: never the number. A
  check refuses a token of 12 to 19 digits only, which could be a card number.
- `billing_payment_agreements` (new): the patient's written agreement to later charges,
  kept with the exact words, their version, the name typed, the time, the address and the
  browser. Only `revoked_at` may change; a trigger refuses any other change and removal.
- `billing_card_arrangements` (new): how the patient chose to pay on a record (an Intake
  case), the saved card, the plan, and the monthly rental's authorization. One per record.
- `billing_card_charges` (new): each charge agreed (today, an instalment, after setup, a
  rental month), with its state and tries.
- `billing_card_charge_attempts` (new): each try at a charge with our idempotency key and
  the provider's answer. Only ever added; a trigger refuses changes and removal.

Forward-only.

Revision ID: t_0056
Revises: t_0055
Create Date: 2026-11-30
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0056"
down_revision: str | None = "t_0055"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.billing_saved_cards (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    provider text NOT NULL,
    token text NOT NULL
        CONSTRAINT billing_saved_cards_token CHECK (
            token <> '' AND token !~ '^[0-9 -]{12,23}$'
        ),
    brand text NOT NULL DEFAULT '',
    last4 text NOT NULL DEFAULT ''
        CONSTRAINT billing_saved_cards_last4 CHECK (last4 ~ '^([0-9]{4})?$'),
    exp_month integer NOT NULL DEFAULT 0
        CONSTRAINT billing_saved_cards_month CHECK (exp_month BETWEEN 0 AND 12),
    exp_year integer NOT NULL DEFAULT 0,
    status text NOT NULL
        CONSTRAINT billing_saved_cards_status CHECK (status IN ('active', 'removed')),
    created_at timestamptz NOT NULL,
    removed_at timestamptz,
    removed_reason text NOT NULL DEFAULT ''
);
CREATE INDEX billing_saved_cards_contact_idx
    ON public.billing_saved_cards (tenant_id, contact_id);

CREATE TABLE public.billing_payment_agreements (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    record_type text NOT NULL,
    record_id uuid NOT NULL,
    kind text NOT NULL
        CONSTRAINT billing_payment_agreements_kind
            CHECK (kind IN ('plan', 'after_setup', 'rental')),
    text text NOT NULL CONSTRAINT billing_payment_agreements_text CHECK (text <> ''),
    version text NOT NULL CONSTRAINT billing_payment_agreements_version CHECK (version <> ''),
    name text NOT NULL CONSTRAINT billing_payment_agreements_name CHECK (name <> ''),
    accepted_at timestamptz NOT NULL,
    ip text NOT NULL DEFAULT '',
    user_agent text NOT NULL DEFAULT '',
    revoked_at timestamptz
);
CREATE INDEX billing_payment_agreements_contact_idx
    ON public.billing_payment_agreements (tenant_id, contact_id);

CREATE FUNCTION public.billing_payment_agreements_kept() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'a payment agreement is kept as accepted'
            USING ERRCODE = 'restrict_violation';
    END IF;
    IF (NEW.id, NEW.tenant_id, NEW.contact_id, NEW.record_type, NEW.record_id, NEW.kind,
        NEW.text, NEW.version, NEW.name, NEW.accepted_at, NEW.ip, NEW.user_agent)
       IS DISTINCT FROM
       (OLD.id, OLD.tenant_id, OLD.contact_id, OLD.record_type, OLD.record_id, OLD.kind,
        OLD.text, OLD.version, OLD.name, OLD.accepted_at, OLD.ip, OLD.user_agent)
       OR (OLD.revoked_at IS NOT NULL AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at) THEN
        RAISE EXCEPTION 'a payment agreement is kept as accepted; only its withdrawal is added'
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER billing_payment_agreements_kept
    BEFORE UPDATE OR DELETE ON public.billing_payment_agreements
    FOR EACH ROW EXECUTE FUNCTION public.billing_payment_agreements_kept();

CREATE TABLE public.billing_card_arrangements (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    record_type text NOT NULL,
    record_id uuid NOT NULL,
    order_id uuid,
    choice text NOT NULL
        CONSTRAINT billing_card_arrangements_choice
            CHECK (choice IN ('full', 'plan', 'after_setup')),
    total_cents bigint NOT NULL
        CONSTRAINT billing_card_arrangements_total CHECK (total_cents >= 0),
    count integer NOT NULL DEFAULT 1
        CONSTRAINT billing_card_arrangements_count CHECK (count BETWEEN 1 AND 12),
    keep_card boolean NOT NULL DEFAULT false,
    session_id text NOT NULL DEFAULT '',
    url text NOT NULL DEFAULT '',
    status text NOT NULL
        CONSTRAINT billing_card_arrangements_status
            CHECK (status IN ('waiting_card', 'active', 'completed', 'stopped')),
    card_id uuid REFERENCES public.billing_saved_cards (id),
    charge_agreement_id uuid REFERENCES public.billing_payment_agreements (id),
    rental_agreement_id uuid REFERENCES public.billing_payment_agreements (id),
    rental_month_cents bigint NOT NULL DEFAULT 0
        CONSTRAINT billing_card_arrangements_rental CHECK (rental_month_cents >= 0),
    rental_status text NOT NULL DEFAULT 'none'
        CONSTRAINT billing_card_arrangements_rental_status
            CHECK (rental_status IN ('none', 'active', 'stopped')),
    rental_next_on date,
    rental_months integer NOT NULL DEFAULT 0,
    stop_reason text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT billing_card_arrangements_record UNIQUE (tenant_id, record_type, record_id),
    -- Later charges need the patient's agreement on file.
    CONSTRAINT billing_card_arrangements_agreed CHECK (
        (choice = 'full' OR charge_agreement_id IS NOT NULL)
        AND (NOT keep_card OR rental_agreement_id IS NOT NULL)
    ),
    CONSTRAINT billing_card_arrangements_card CHECK (status = 'waiting_card' OR card_id IS NOT NULL)
);
CREATE INDEX billing_card_arrangements_live_idx
    ON public.billing_card_arrangements (tenant_id, status);
CREATE INDEX billing_card_arrangements_contact_idx
    ON public.billing_card_arrangements (tenant_id, contact_id);

CREATE TABLE public.billing_card_charges (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    arrangement_id uuid NOT NULL REFERENCES public.billing_card_arrangements (id),
    kind text NOT NULL
        CONSTRAINT billing_card_charges_kind
            CHECK (kind IN ('full', 'instalment', 'after_setup', 'rental')),
    number integer NOT NULL CONSTRAINT billing_card_charges_number CHECK (number >= 1),
    amount_cents bigint NOT NULL CONSTRAINT billing_card_charges_amount CHECK (amount_cents > 0),
    due_on date,
    status text NOT NULL
        CONSTRAINT billing_card_charges_status
            CHECK (status IN ('scheduled', 'paid', 'retrying', 'needs_person', 'cancelled')),
    tries integer NOT NULL DEFAULT 0 CONSTRAINT billing_card_charges_tries CHECK (tries >= 0),
    next_try_on date,
    payment_id uuid REFERENCES public.billing_payments (id),
    last_code text NOT NULL DEFAULT '',
    CONSTRAINT billing_card_charges_unique UNIQUE (arrangement_id, kind, number),
    CONSTRAINT billing_card_charges_paid CHECK (status <> 'paid' OR payment_id IS NOT NULL)
);
CREATE INDEX billing_card_charges_due_idx
    ON public.billing_card_charges (tenant_id, status, due_on);

CREATE TABLE public.billing_card_charge_attempts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    charge_id uuid NOT NULL REFERENCES public.billing_card_charges (id),
    card_id uuid NOT NULL REFERENCES public.billing_saved_cards (id),
    key text NOT NULL CONSTRAINT billing_card_charge_attempts_key CHECK (key <> ''),
    amount_cents bigint NOT NULL,
    at timestamptz NOT NULL,
    outcome text NOT NULL
        CONSTRAINT billing_card_charge_attempts_outcome
            CHECK (outcome IN ('approved', 'declined', 'unknown')),
    provider_ref text NOT NULL DEFAULT '',
    payment_id uuid REFERENCES public.billing_payments (id),
    code text NOT NULL DEFAULT '',
    by_user uuid
);
CREATE INDEX billing_card_charge_attempts_charge_idx
    ON public.billing_card_charge_attempts (tenant_id, charge_id, at);

CREATE TRIGGER billing_card_charge_attempts_kept
    BEFORE UPDATE OR DELETE ON public.billing_card_charge_attempts
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
