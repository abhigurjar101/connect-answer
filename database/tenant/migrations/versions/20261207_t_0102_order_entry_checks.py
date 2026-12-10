"""Wave 3 order entry to qualification checks (master prompt v4 feature audit, builder H1).

- `orders_orders`: the referring provider beside the prescriber, the primary care provider,
  and the payer contract (kept by billing, no key) the order is under. Empty for every
  order made before.
- `billing_claims`: the referring provider and the contract, copied from the order when the
  claim is made. Empty for every claim made before.
- `orders_entry_switches`: the organization's order entry switches (Intake's orders
  validated as a person's; a manager's approval by order value). No row: every switch off.
- `orders_attestations`: an order's clinical reviews and supplier disclosures, only ever
  added; a withdrawn one keeps who and when. Codes and short notes; no clinical words.

Revision ID: t_0102
Revises: t_0101
Create Date: 2026-12-07
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0102"
down_revision: str | None = "t_0101"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.orders_orders
    ADD COLUMN referring_name text NOT NULL DEFAULT '',
    ADD COLUMN referring_npi text NOT NULL DEFAULT '',
    ADD COLUMN pcp_name text NOT NULL DEFAULT '',
    ADD COLUMN pcp_npi text NOT NULL DEFAULT '',
    ADD COLUMN contract_id uuid;

ALTER TABLE public.billing_claims
    ADD COLUMN referring_name text NOT NULL DEFAULT '',
    ADD COLUMN referring_npi text NOT NULL DEFAULT '',
    ADD COLUMN contract_id uuid;

CREATE TABLE public.orders_entry_switches (
    tenant_id uuid PRIMARY KEY,
    intake_validation boolean NOT NULL DEFAULT false,
    value_approval boolean NOT NULL DEFAULT false,
    approval_cents bigint,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT orders_entry_switches_amount
        CHECK (approval_cents IS NULL OR approval_cents > 0),
    CONSTRAINT orders_entry_switches_value
        CHECK (NOT value_approval OR approval_cents IS NOT NULL)
);

CREATE TABLE public.orders_attestations (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    kind text NOT NULL,
    code text NOT NULL,
    note text NOT NULL DEFAULT '',
    by_user uuid NOT NULL,
    at timestamptz NOT NULL,
    withdrawn_at timestamptz,
    withdrawn_by uuid,
    CONSTRAINT orders_attestations_kind CHECK (kind IN ('clinical_review', 'disclosure')),
    CONSTRAINT orders_attestations_note CHECK (char_length(note) <= 500)
);

CREATE INDEX orders_attestations_order ON public.orders_attestations (tenant_id, order_id);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
