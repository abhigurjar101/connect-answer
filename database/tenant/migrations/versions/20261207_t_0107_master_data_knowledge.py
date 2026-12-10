"""Healthcare Core master data and the knowledge library (wave 3, builder L).

Each section below names the tables it adds; every one is new or gains only nullable columns or
columns with a default, so nothing that exists today changes what it does.

Revision ID: t_0107
Revises: t_0106
Create Date: 2026-12-07
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0107"
down_revision: str | None = "t_0104"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# ---- section: knowledge (sources, access, dataset versions, notifications) -----------------
_KNOWLEDGE = """
-- knowledge_org_sources.governance (new column): where the original lives, its licence,
-- the shape of its rows, how often it changes, who may see it (empty: everyone with
-- knowledge access) and whether it can be read at all ('inaccessible': known but not
-- readable, an open dependency that is never searched or approved).
ALTER TABLE public.knowledge_org_sources
    ADD COLUMN governance jsonb NOT NULL DEFAULT '{}'::jsonb;
-- knowledge_org_passages.plan (new column): the one plan a source is scoped to; empty for
-- every plan of the payer.
ALTER TABLE public.knowledge_org_passages
    ADD COLUMN plan varchar(100) NOT NULL DEFAULT '';
-- knowledge_benchmarks (new): operational benchmark values per period with their sample
-- size, computed from Intelligence events. Only added to.
CREATE TABLE public.knowledge_benchmarks (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    metric varchar(60) NOT NULL CONSTRAINT knowledge_benchmarks_metric
        CHECK (metric ~ '^[a-z][a-z0-9_]{1,59}$'),
    period_start date NOT NULL,
    period_end date NOT NULL,
    value numeric(14, 4) NOT NULL CONSTRAINT knowledge_benchmarks_value CHECK (value >= 0),
    sample_size integer NOT NULL CONSTRAINT knowledge_benchmarks_sample CHECK (sample_size >= 1),
    computed_at timestamptz NOT NULL,
    computed_by varchar(200) NOT NULL,
    CONSTRAINT knowledge_benchmarks_period CHECK (period_end >= period_start)
);
CREATE INDEX knowledge_benchmarks_metric_idx
    ON public.knowledge_benchmarks (tenant_id, metric, period_end DESC);
-- workqueue_items.source gains `knowledge`: a published library change is told to the
-- organization as an item in its inbox, to review and close.
ALTER TABLE public.workqueue_items DROP CONSTRAINT workqueue_items_source;
ALTER TABLE public.workqueue_items ADD CONSTRAINT workqueue_items_source
    CHECK (source IN ('person', 'intake', 'orders', 'scheduling', 'inventory', 'billing',
                      'resupply', 'compliance', 'crm', 'payables', 'integrations', 'coverage',
                      'portal', 'acquisition', 'employees', 'legacy', 'knowledge'));
"""
# ---- end section: knowledge ----------------------------------------------------------------


# ---- section: coverage (payer and plan history, aliases, administrators, networks) ---------
_COVERAGE = """
ALTER TABLE public.coverage_payers ADD COLUMN end_date date;
ALTER TABLE public.coverage_payer_plans ADD COLUMN end_date date;
ALTER TABLE public.coverage_payer_plans ADD COLUMN administrator_id uuid;
ALTER TABLE public.coverage_payer_plans ADD COLUMN network_id uuid;

CREATE TABLE public.coverage_plan_parties (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT coverage_plan_parties_kind
        CHECK (kind IN ('administrator', 'network')),
    name text NOT NULL CONSTRAINT coverage_plan_parties_name
        CHECK (length(name) BETWEEN 1 AND 200),
    code text NOT NULL DEFAULT '' CONSTRAINT coverage_plan_parties_code CHECK (length(code) <= 45),
    phone text NOT NULL DEFAULT '',
    website text NOT NULL DEFAULT '',
    notes text NOT NULL DEFAULT '' CONSTRAINT coverage_plan_parties_notes
        CHECK (length(notes) <= 1000),
    active boolean NOT NULL DEFAULT true,
    source text NOT NULL DEFAULT 'person' CONSTRAINT coverage_plan_parties_source
        CHECK (source IN ('person', 'legacy')),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    updated_by uuid
);
CREATE UNIQUE INDEX coverage_plan_parties_name_unique
    ON public.coverage_plan_parties (tenant_id, kind, lower(name));

CREATE TABLE public.coverage_source_ids (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    entity_kind text NOT NULL CONSTRAINT coverage_source_ids_kind
        CHECK (entity_kind IN ('payer', 'plan', 'administrator', 'network')),
    entity_key text NOT NULL CONSTRAINT coverage_source_ids_key
        CHECK (length(entity_key) BETWEEN 1 AND 80),
    system text NOT NULL CONSTRAINT coverage_source_ids_system
        CHECK (system ~ '^[a-z][a-z0-9_.-]{0,39}$'),
    source_id text NOT NULL CONSTRAINT coverage_source_ids_source
        CHECK (length(source_id) BETWEEN 1 AND 120),
    note text NOT NULL DEFAULT '' CONSTRAINT coverage_source_ids_note CHECK (length(note) <= 500),
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    created_by uuid,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);
CREATE UNIQUE INDEX coverage_source_ids_unique
    ON public.coverage_source_ids (tenant_id, entity_kind, system, source_id) WHERE active;
CREATE INDEX coverage_source_ids_entity
    ON public.coverage_source_ids (tenant_id, entity_kind, entity_key);

CREATE TABLE public.coverage_master_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    entity_kind text NOT NULL CONSTRAINT coverage_master_history_kind
        CHECK (entity_kind IN ('payer', 'plan', 'administrator', 'network', 'source_id')),
    entity_key text NOT NULL CONSTRAINT coverage_master_history_key
        CHECK (length(entity_key) BETWEEN 1 AND 80),
    at timestamptz NOT NULL,
    by_user uuid,
    action text NOT NULL CONSTRAINT coverage_master_history_action
        CHECK (action IN ('added', 'changed', 'deactivated', 'reactivated', 'ended',
                          'list_saved', 'removed')),
    changes jsonb NOT NULL DEFAULT '[]'::jsonb,
    note text NOT NULL DEFAULT '' CONSTRAINT coverage_master_history_note
        CHECK (length(note) <= 1000)
);
CREATE INDEX coverage_master_history_entity
    ON public.coverage_master_history (tenant_id, entity_kind, entity_key, at DESC);

CREATE FUNCTION public.coverage_master_history_kept() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'coverage history is only added to';
END;
$$;
CREATE TRIGGER coverage_master_history_kept
    BEFORE UPDATE OR DELETE ON public.coverage_master_history
    FOR EACH ROW EXECUTE FUNCTION public.coverage_master_history_kept();
"""
# ---- end section: coverage -----------------------------------------------------------------


# ---- section: billing (fee schedule approval, column maps, contract precedence) ------------
_BILLING = """
ALTER TABLE public.billing_fee_versions
    ADD COLUMN needs_approval boolean NOT NULL DEFAULT false;

CREATE TABLE public.billing_fee_version_decisions (
    version_id uuid PRIMARY KEY REFERENCES public.billing_fee_versions (id),
    tenant_id uuid NOT NULL,
    decision text NOT NULL CONSTRAINT billing_fee_version_decisions_decision
        CHECK (decision IN ('approved', 'rejected')),
    decided_by uuid NOT NULL,
    decided_at timestamptz NOT NULL,
    note text NOT NULL DEFAULT ''
        CONSTRAINT billing_fee_version_decisions_note CHECK (length(note) <= 500)
);
CREATE TRIGGER billing_fee_version_decisions_kept
    BEFORE UPDATE OR DELETE ON public.billing_fee_version_decisions
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();

CREATE TABLE public.billing_pricing_settings (
    tenant_id uuid PRIMARY KEY,
    versions_need_approval boolean NOT NULL DEFAULT false,
    contract_precedence text NOT NULL DEFAULT 'warn'
        CONSTRAINT billing_pricing_settings_precedence
        CHECK (contract_precedence IN ('warn', 'latest_effective', 'priority')),
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

CREATE TABLE public.billing_fee_import_maps (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL CONSTRAINT billing_fee_import_maps_name
        CHECK (length(name) BETWEEN 1 AND 80),
    columns jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL,
    created_by uuid,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT billing_fee_import_maps_unique UNIQUE (tenant_id, name)
);

ALTER TABLE public.billing_contracts
    ADD COLUMN priority integer CONSTRAINT billing_contracts_priority
        CHECK (priority IS NULL OR priority BETWEEN 1 AND 999);
"""
# ---- end section: billing ------------------------------------------------------------------


# ---- section: orders, inventory and templates (versions, links, product master) ------------
_ORDERS = """
CREATE FUNCTION public.order_type_versions_kept() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'order type versions are only added to';
END;
$$;

CREATE TABLE public.order_type_versions (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_type text NOT NULL CONSTRAINT order_type_versions_type
        CHECK (length(order_type) BETWEEN 1 AND 40),
    version integer NOT NULL CONSTRAINT order_type_versions_version CHECK (version >= 1),
    at timestamptz NOT NULL,
    by_user uuid,
    changed text[] NOT NULL DEFAULT '{}',
    snapshot jsonb NOT NULL,
    note text NOT NULL DEFAULT '' CONSTRAINT order_type_versions_note CHECK (length(note) <= 500),
    CONSTRAINT order_type_versions_unique UNIQUE (tenant_id, order_type, version)
);
CREATE TRIGGER order_type_versions_kept BEFORE UPDATE OR DELETE ON public.order_type_versions
    FOR EACH ROW EXECUTE FUNCTION public.order_type_versions_kept();

CREATE TABLE public.order_type_links (
    tenant_id uuid NOT NULL,
    order_type text NOT NULL CONSTRAINT order_type_links_type
        CHECK (length(order_type) BETWEEN 1 AND 40),
    capabilities text[] NOT NULL DEFAULT '{}',
    product_ids uuid[] NOT NULL DEFAULT '{}',
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, order_type)
);

CREATE TABLE public.inventory_product_families (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    code text NOT NULL CONSTRAINT inventory_product_families_code
        CHECK (code ~ '^[A-Z0-9][A-Z0-9_-]{0,39}$'),
    name text NOT NULL CONSTRAINT inventory_product_families_name
        CHECK (length(name) BETWEEN 1 AND 120),
    hcpcs text[] NOT NULL DEFAULT '{}',
    required_documents text[] NOT NULL DEFAULT '{}',
    needs_review boolean NOT NULL DEFAULT false,
    active boolean NOT NULL DEFAULT true,
    note text NOT NULL DEFAULT '' CONSTRAINT inventory_product_families_note
        CHECK (length(note) <= 1000),
    created_at timestamptz NOT NULL,
    created_by uuid,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT inventory_product_families_unique UNIQUE (tenant_id, code)
);

CREATE TABLE public.inventory_product_members (
    tenant_id uuid NOT NULL,
    item_id uuid NOT NULL REFERENCES public.inventory_items (id),
    family_id uuid NOT NULL REFERENCES public.inventory_product_families (id),
    required_documents text[] NOT NULL DEFAULT '{}',
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, item_id)
);
CREATE INDEX inventory_product_members_family_idx
    ON public.inventory_product_members (tenant_id, family_id);

CREATE TABLE public.inventory_product_relationships (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    from_kind text NOT NULL CONSTRAINT inventory_product_relationships_from
        CHECK (from_kind IN ('item', 'hcpcs', 'family')),
    from_ref text NOT NULL CHECK (length(from_ref) BETWEEN 1 AND 60),
    kind text NOT NULL CONSTRAINT inventory_product_relationships_kind
        CHECK (kind IN ('accessory_of', 'replaces', 'resupply_of', 'bundled_with', 'requires')),
    to_kind text NOT NULL CONSTRAINT inventory_product_relationships_to
        CHECK (to_kind IN ('item', 'hcpcs', 'family')),
    to_ref text NOT NULL CHECK (length(to_ref) BETWEEN 1 AND 60),
    note text NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    needs_review boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL,
    created_by uuid,
    CONSTRAINT inventory_product_relationships_unique
        UNIQUE (tenant_id, from_kind, from_ref, kind, to_kind, to_ref)
);
CREATE INDEX inventory_product_relationships_from_idx
    ON public.inventory_product_relationships (tenant_id, from_kind, from_ref);
CREATE INDEX inventory_product_relationships_to_idx
    ON public.inventory_product_relationships (tenant_id, to_kind, to_ref);

CREATE TABLE public.messaging_template_versions (
    tenant_id uuid NOT NULL,
    owner text NOT NULL,
    key text NOT NULL,
    channel text NOT NULL,
    version integer NOT NULL CONSTRAINT messaging_template_versions_version
        CHECK (version >= 1),
    body text NOT NULL DEFAULT '',
    state text NOT NULL CONSTRAINT messaging_template_versions_state
        CHECK (state IN ('in_use', 'waiting', 'replaced')),
    saved_at timestamptz NOT NULL,
    saved_by uuid,
    approved_at timestamptz,
    approved_by uuid,
    approval_note text NOT NULL DEFAULT ''
        CONSTRAINT messaging_template_versions_note CHECK (length(approval_note) <= 500),
    PRIMARY KEY (tenant_id, owner, key, channel, version),
    CONSTRAINT messaging_template_versions_approved
        CHECK ((approved_at IS NULL) = (approved_by IS NULL))
);

CREATE TABLE public.messaging_template_settings (
    tenant_id uuid PRIMARY KEY,
    approved_only boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);
"""
# ---- end section: orders -------------------------------------------------------------------


# ---- section: rules and checks (Rx requirements, diagnosis mapping, plan scope) ------------
_RULES = """
-- rules_feature_switches (new): a switch of the organization that changes what an existing
-- check does, such as Intake reading the payer prescription rules (`rx_payer_rules`). No
-- row: off, for every organization, until a person switches it on after a preview.
-- The list checks keep their level in rules_check_levels (t_0096); the prescription rules
-- and the diagnosis mappings are rule sets (rules_rule_sets), so they need no table.
CREATE TABLE public.rules_feature_switches (
    tenant_id uuid NOT NULL,
    key text NOT NULL CONSTRAINT rules_feature_switches_key CHECK (key ~ '^[a-z][a-z0-9_]{1,59}$'),
    "on" boolean NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, key)
);
"""
# ---- end section: rules --------------------------------------------------------------------


def upgrade() -> None:
    bind = op.get_bind()
    for sql in (_KNOWLEDGE, _COVERAGE, _BILLING, _ORDERS, _RULES):
        bind.exec_driver_sql(sql)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
