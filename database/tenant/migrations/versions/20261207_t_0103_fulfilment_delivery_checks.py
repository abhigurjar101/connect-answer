"""Wave 3 fulfilment, delivery and after-delivery checks (master prompt v4, builder H2).

Orders:
- No table change. The fulfilment and delivery checks (`stock_held`, `equipment_matches`,
  `address_complete`, `appointment_confirmed`, `delivery_proof_present`,
  `continued_use_documented`) read what other modules keep; they are chosen in the Check
  Studio like every order check and are off until an organization chooses them.

Billing:
- `billing_options` gains three safety switches, each off for every organization until a
  person previews and switches it on (written to the audit log): `deductible_unknown` (a
  missing deductible or co-insurance makes the share estimate unknown, never zero),
  `proof_before_claim` (a delivered order is charged and claimed only with proof of
  delivery) and `route_enforced` (a claim routed paper, portal or invoice is never sent
  electronically); with who switched them last and when.
- `billing_share_estimates.unknown`: why an estimate has no figure, or empty; an unknown
  estimate keeps no split (its cents are not a share).
- `billing_claim_routes` gains the route's required fields, the authorization reference and
  an idempotency key (stable per claim, route and matrix version).
- `billing_claim_route_sends` (new): each claim sent by its route, one row per idempotency
  key, with the attempts (retries), the acknowledgement and who sent it.

Intake:
- No table change. The delay notice (`delay_notice`, `delay_notice_days`), the delivery
  follow-up (`delivery_follow_up`, `delivery_follow_up_days`) and overdue items on the
  built-in process (`builtin_overdue`, `builtin_hours`) are new keys in the existing
  per-organization switches row `intake_accuracy.data` (t_0088); a row without them keeps
  both off, as every organization starts.

Revision ID: t_0103
Revises: t_0102
Create Date: 2026-12-07
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0103"
down_revision: str | None = "t_0102"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# ---- Orders --------------------------------------------------------------------------
_ORDERS_SQL = """
"""

# ---- Billing -------------------------------------------------------------------------
_BILLING_SQL = """
ALTER TABLE public.billing_options
    ADD COLUMN deductible_unknown boolean NOT NULL DEFAULT false,
    ADD COLUMN proof_before_claim boolean NOT NULL DEFAULT false,
    ADD COLUMN route_enforced boolean NOT NULL DEFAULT false,
    ADD COLUMN switches_updated_at timestamptz,
    ADD COLUMN switches_updated_by uuid;

ALTER TABLE public.billing_share_estimates
    ADD COLUMN unknown text NOT NULL DEFAULT '';
ALTER TABLE public.billing_share_estimates
    DROP CONSTRAINT billing_share_estimates_split,
    ADD CONSTRAINT billing_share_estimates_split CHECK (
        (unknown <> '' AND patient_cents = 0 AND payer_cents = 0)
        OR (
            patient_cents >= 0 AND patient_cents <= allowed_cents
            AND payer_cents = allowed_cents - patient_cents
        )
    );

ALTER TABLE public.billing_claim_routes
    ADD COLUMN required_fields text[] NOT NULL DEFAULT '{}',
    ADD COLUMN authorization_ref text NOT NULL DEFAULT '',
    ADD COLUMN idempotency_key text NOT NULL DEFAULT '';

CREATE TABLE public.billing_claim_route_sends (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    claim_id uuid NOT NULL REFERENCES public.billing_claims (id),
    route_id uuid NOT NULL REFERENCES public.billing_claim_routes (id),
    route text NOT NULL CONSTRAINT billing_claim_route_sends_route CHECK (route <> ''),
    idempotency_key text NOT NULL
        CONSTRAINT billing_claim_route_sends_key_given CHECK (idempotency_key <> ''),
    how text NOT NULL CONSTRAINT billing_claim_route_sends_how
        CHECK (how IN ('electronic', 'paper', 'portal')),
    required_fields text[] NOT NULL DEFAULT '{}',
    authorization_ref text NOT NULL DEFAULT '',
    attempts integer NOT NULL DEFAULT 1
        CONSTRAINT billing_claim_route_sends_attempts CHECK (attempts >= 1),
    first_at timestamptz NOT NULL,
    last_at timestamptz NOT NULL,
    acknowledgement text NOT NULL DEFAULT ''
        CONSTRAINT billing_claim_route_sends_ack
        CHECK (acknowledgement IN ('', 'accepted', 'rejected')),
    acknowledgement_note text NOT NULL DEFAULT '',
    acknowledged_at timestamptz,
    by_user uuid,
    CONSTRAINT billing_claim_route_sends_key UNIQUE (tenant_id, idempotency_key)
);
CREATE INDEX billing_claim_route_sends_claim_idx
    ON public.billing_claim_route_sends (tenant_id, claim_id);
"""

# ---- Intake --------------------------------------------------------------------------
_INTAKE_SQL = """
"""


def upgrade() -> None:
    bind = op.get_bind()
    for sql in (_ORDERS_SQL, _BILLING_SQL, _INTAKE_SQL):
        if sql.strip():
            bind.exec_driver_sql(sql)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
