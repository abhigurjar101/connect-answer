"""Claim line narratives and modifier proposals (master prompt v4, workstream 15, release C).

Billing (`modules/billing`), all new tables; nothing existing changes:

- `billing_coding_settings`: the organization's mode, `off` (no row: off), `suggest` or
  `auto`. Off, every claim is sent exactly as before.
- `billing_coding_facts`: an order's facts for its narratives and modifiers (the situation,
  the base equipment, new or used, and yes/no answers a person recorded from the documents),
  one sealed JSON object per order.
- `billing_coding_proposals`: each narrative or modifier proposed for a claim line, with its
  reason, the rule set version it came from, the facts it lacks, and what was decided (open,
  accepted, applied by the organization's `auto` mode, set aside with a reason, superseded).
  A narrative is sealed.
- `billing_claim_line_narratives`: the narrative a line sends as its note once accepted,
  sealed, one per line. A line without one sends the fee line's claim note, as before.

The narrative templates and the modifier rules are rule sets of the kinds `claim_narrative`
and `claim_modifiers`, kept by `rules` in its own tables.

Revision ID: t_0097
Revises: t_0096
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0097"
down_revision: str | None = "t_0096"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BILLING = """
CREATE TABLE public.billing_coding_settings (
    tenant_id uuid PRIMARY KEY,
    mode text NOT NULL DEFAULT 'off'
        CONSTRAINT billing_coding_settings_mode CHECK (mode IN ('off', 'suggest', 'auto')),
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

CREATE TABLE public.billing_coding_facts (
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    facts_sealed bytea NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, order_id)
);

CREATE TABLE public.billing_coding_proposals (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    claim_id uuid NOT NULL REFERENCES public.billing_claims (id),
    claim_line_id uuid NOT NULL,
    kind text NOT NULL
        CONSTRAINT billing_coding_proposals_kind CHECK (kind IN ('narrative', 'modifier')),
    modifier text NOT NULL DEFAULT '',
    narrative_sealed bytea,
    reason text NOT NULL DEFAULT '',
    source text NOT NULL DEFAULT '',
    rule_set_id uuid,
    rule_version integer,
    template_key text NOT NULL DEFAULT '',
    missing text[] NOT NULL DEFAULT '{}',
    conflict text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT 'open'
        CONSTRAINT billing_coding_proposals_status
        CHECK (status IN ('open', 'accepted', 'applied', 'dismissed', 'superseded')),
    created_at timestamptz NOT NULL,
    decided_at timestamptz,
    decided_by uuid,
    decided_how text NOT NULL DEFAULT ''
        CONSTRAINT billing_coding_proposals_how CHECK (decided_how IN ('', 'person', 'auto')),
    dismiss_reason text NOT NULL DEFAULT '',
    CONSTRAINT billing_coding_proposals_modifier
        CHECK (kind <> 'modifier' OR modifier <> ''),
    CONSTRAINT billing_coding_proposals_dismissed
        CHECK (status <> 'dismissed' OR dismiss_reason <> '')
);
CREATE INDEX billing_coding_proposals_claim_idx
    ON public.billing_coding_proposals (tenant_id, claim_id);
CREATE INDEX billing_coding_proposals_decided_idx
    ON public.billing_coding_proposals (tenant_id, decided_at)
    WHERE decided_at IS NOT NULL;

CREATE TABLE public.billing_claim_line_narratives (
    tenant_id uuid NOT NULL,
    claim_line_id uuid NOT NULL,
    claim_id uuid NOT NULL REFERENCES public.billing_claims (id),
    narrative_sealed bytea NOT NULL,
    proposal_id uuid REFERENCES public.billing_coding_proposals (id),
    set_at timestamptz NOT NULL,
    set_by uuid,
    set_how text NOT NULL DEFAULT 'person'
        CONSTRAINT billing_claim_line_narratives_how CHECK (set_how IN ('person', 'auto')),
    PRIMARY KEY (tenant_id, claim_line_id)
);
CREATE INDEX billing_claim_line_narratives_claim_idx
    ON public.billing_claim_line_narratives (tenant_id, claim_id);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_BILLING)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
