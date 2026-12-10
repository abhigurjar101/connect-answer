"""Payer, contract and routing depth; order type additions and their legacy import.

Coverage (`modules/coverage`):

- `coverage_payer_plans` (new): a payer's plans and groups. A plan has a code (as a policy's
  plan number names it), a name, a type, its administrator and network; a group has a code
  (as a policy's group number names it), its employer and, when known, the plan it is
  under. The payer record and its matching are unchanged; nothing joins by a key.

Billing (`modules/billing`):

- `billing_contracts` (new): a contract with a payer, by version, with its dates, the
  document it is written in, the fee schedule it prices with, and whether its terms are
  restricted to people who may see contract rates.
- `billing_fee_schedules` gains an optional plan and billing entity. Empty, as every
  existing schedule is, the schedule is found exactly as before.
- `billing_claim_holds.kind` gains `route_review`: the claim routing matrix found no
  route, an expired one or two that disagree.
- `billing_claim_routes` (new): each routing decision for a claim, with the rule set
  version, the row and its reason. Only added.
- `billing_route_labels` (new): the existing product's claim route labels ("Ready For
  Platform", "Ready for HCFA") mapped to a route, used only once a person confirms them.

Reference (`modules/reference`):

- `reference_code_crosswalk` (new): an old billing code replaced by a new one from a date
  of service. Read only by the "code changed for this date" warning.

Orders (`modules/orders`):

- `orders_types.profile`: urgency, service or equipment, effective dates and the claim
  route of a type, one JSON object. None: never saved.
- `orders_legacy_statuses` (new): the existing product's order statuses mapped to a status.
- `orders_type_imports` (new): order types and AI configs loaded from the existing product,
  kept as drafts with their source until a person accepts or dismisses each. Accepting
  never overwrites a type or an AI config that is already there.

Revision ID: t_0095
Revises: t_0094
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0095"
down_revision: str | None = "t_0093"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COVERAGE = """
CREATE TABLE public.coverage_payer_plans (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    payer_id text NOT NULL CONSTRAINT coverage_payer_plans_payer CHECK (payer_id <> ''),
    kind text NOT NULL CONSTRAINT coverage_payer_plans_kind CHECK (kind IN ('plan', 'group')),
    code text NOT NULL CONSTRAINT coverage_payer_plans_code CHECK (code <> ''),
    name text NOT NULL DEFAULT '',
    plan_id uuid REFERENCES public.coverage_payer_plans (id),
    plan_type text NOT NULL DEFAULT '',
    administrator text NOT NULL DEFAULT '',
    employer text NOT NULL DEFAULT '',
    network text NOT NULL DEFAULT '',
    notes text NOT NULL DEFAULT '',
    active boolean NOT NULL DEFAULT true,
    source text NOT NULL DEFAULT 'person'
        CONSTRAINT coverage_payer_plans_source CHECK (source IN ('person', 'legacy')),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    updated_by uuid,
    CONSTRAINT coverage_payer_plans_unique UNIQUE (tenant_id, payer_id, kind, code),
    CONSTRAINT coverage_payer_plans_group_plan CHECK (kind = 'group' OR plan_id IS NULL)
);
CREATE INDEX coverage_payer_plans_payer_idx ON public.coverage_payer_plans (tenant_id, payer_id);
"""

_BILLING = """
CREATE TABLE public.billing_contracts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    family_id uuid NOT NULL,
    version integer NOT NULL CONSTRAINT billing_contracts_version CHECK (version >= 1),
    payer_id text NOT NULL CONSTRAINT billing_contracts_payer CHECK (payer_id <> ''),
    plan_id text NOT NULL DEFAULT '',
    billing_entity_id text NOT NULL DEFAULT '',
    branch_id uuid,
    name text NOT NULL CONSTRAINT billing_contracts_name CHECK (name <> ''),
    effective_from date NOT NULL,
    effective_to date,
    document_id uuid,
    fee_schedule_id uuid REFERENCES public.billing_fee_schedules (id),
    restricted boolean NOT NULL DEFAULT false,
    terms text NOT NULL DEFAULT '',
    notes text NOT NULL DEFAULT '',
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    updated_by uuid,
    CONSTRAINT billing_contracts_dates
        CHECK (effective_to IS NULL OR effective_to >= effective_from),
    CONSTRAINT billing_contracts_family_version UNIQUE (tenant_id, family_id, version)
);
CREATE INDEX billing_contracts_payer_idx ON public.billing_contracts (tenant_id, payer_id);

ALTER TABLE public.billing_fee_schedules
    ADD COLUMN plan_id text NOT NULL DEFAULT '',
    ADD COLUMN billing_entity_id text NOT NULL DEFAULT '';
ALTER TABLE public.billing_fee_schedules DROP CONSTRAINT billing_fee_schedules_scope_unique;
ALTER TABLE public.billing_fee_schedules ADD CONSTRAINT billing_fee_schedules_scope_unique
    UNIQUE NULLS NOT DISTINCT (tenant_id, payer_id, plan_id, billing_entity_id, branch_id, region);

ALTER TABLE public.billing_claim_holds DROP CONSTRAINT billing_claim_holds_kind;
ALTER TABLE public.billing_claim_holds ADD CONSTRAINT billing_claim_holds_kind
    CHECK (kind IN ('manual', 'span_date', 'unassigned', 'statement', 'reprint', 'route_review'));

CREATE TABLE public.billing_claim_routes (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    claim_id uuid NOT NULL REFERENCES public.billing_claims (id),
    decided_at timestamptz NOT NULL,
    outcome text NOT NULL CONSTRAINT billing_claim_routes_outcome
        CHECK (outcome IN ('routed', 'unknown', 'expired', 'conflict')),
    route text NOT NULL DEFAULT '',
    rule_set_id uuid,
    rule_version integer,
    row_keys text[] NOT NULL DEFAULT '{}',
    reason text NOT NULL DEFAULT '',
    facts jsonb NOT NULL DEFAULT '{}'::jsonb,
    by_user uuid,
    by_module text NOT NULL DEFAULT ''
);
CREATE INDEX billing_claim_routes_claim_idx ON public.billing_claim_routes (tenant_id, claim_id);

CREATE TABLE public.billing_route_labels (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    label text NOT NULL CONSTRAINT billing_route_labels_label CHECK (label <> ''),
    label_key text NOT NULL,
    route text NOT NULL DEFAULT '',
    claim_status text NOT NULL DEFAULT '',
    note text NOT NULL DEFAULT '',
    confirmed boolean NOT NULL DEFAULT false,
    confirmed_at timestamptz,
    confirmed_by uuid,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT billing_route_labels_unique UNIQUE (tenant_id, label_key),
    CONSTRAINT billing_route_labels_confirmed CHECK (NOT confirmed OR route <> '')
);
"""

_REFERENCE = """
CREATE TABLE public.reference_code_crosswalk (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    old_code text NOT NULL CONSTRAINT reference_code_crosswalk_old CHECK (old_code <> ''),
    new_code text NOT NULL CONSTRAINT reference_code_crosswalk_new CHECK (new_code <> ''),
    effective_from date NOT NULL,
    effective_to date,
    note text NOT NULL DEFAULT '',
    source text NOT NULL DEFAULT 'person'
        CONSTRAINT reference_code_crosswalk_source CHECK (source IN ('person', 'legacy', 'file')),
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    updated_by uuid,
    CONSTRAINT reference_code_crosswalk_dates
        CHECK (effective_to IS NULL OR effective_to >= effective_from),
    CONSTRAINT reference_code_crosswalk_codes CHECK (old_code <> new_code),
    CONSTRAINT reference_code_crosswalk_unique UNIQUE (tenant_id, old_code, new_code, effective_from)
);
CREATE INDEX reference_code_crosswalk_old_idx ON public.reference_code_crosswalk (tenant_id, old_code);
CREATE INDEX reference_code_crosswalk_new_idx ON public.reference_code_crosswalk (tenant_id, new_code);
"""

_ORDERS = """
ALTER TABLE public.orders_types ADD COLUMN profile jsonb;

CREATE TABLE public.orders_legacy_statuses (
    tenant_id uuid NOT NULL,
    status_key text NOT NULL,
    legacy_status text NOT NULL CONSTRAINT orders_legacy_statuses_label CHECK (legacy_status <> ''),
    order_status text NOT NULL DEFAULT '',
    note text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, status_key)
);

CREATE TABLE public.orders_type_imports (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT orders_type_imports_kind
        CHECK (kind IN ('order_type', 'ai_config')),
    legacy_id text NOT NULL CONSTRAINT orders_type_imports_legacy CHECK (legacy_id <> ''),
    code text NOT NULL DEFAULT '',
    name text NOT NULL DEFAULT '',
    data jsonb NOT NULL DEFAULT '{}'::jsonb,
    source text NOT NULL DEFAULT 'legacy',
    provenance jsonb NOT NULL DEFAULT '{}'::jsonb,
    state text NOT NULL DEFAULT 'draft'
        CONSTRAINT orders_type_imports_state CHECK (state IN ('draft', 'accepted', 'dismissed')),
    result text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    decided_at timestamptz,
    decided_by uuid,
    CONSTRAINT orders_type_imports_unique UNIQUE (tenant_id, kind, legacy_id)
);
CREATE INDEX orders_type_imports_state_idx ON public.orders_type_imports (tenant_id, state);
"""


def upgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql(_COVERAGE)
    bind.exec_driver_sql(_BILLING)
    bind.exec_driver_sql(_REFERENCE)
    bind.exec_driver_sql(_ORDERS)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
