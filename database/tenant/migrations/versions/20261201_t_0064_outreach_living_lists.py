"""Sam's living lists (campaigns Phase 3): import batches, where each detail came from,
organizations, saved column mappings, the address check before a first email, and
do-not-contact for a whole organization or email domain.

New tables:
- `sales_orgs`: one organization, by email domain (business addresses) or, when there is
  no business domain, by its normalised name. `do_not_contact` stops everyone there.
  `sales_orgs_domain_once` and `sales_orgs_name_once` keep one row per key.
- `sales_domain_blocks`: an email domain marked do not contact.
- `sales_mapping_profiles`: an approved column mapping for one source (its name and the
  signature of its header row), applied to the next file from that source.
- `sales_import_batches`: every upload (Leads tab, Campaigns intake, Imports): its file
  name, who and when, the mapping and profile, counts, and for a re-import the difference
  from what Sam already has, kept until it is applied.
- `sales_lead_sources`: per lead, per batch and per detail, the value the file gave, the
  value Sam kept, and how sure the file was.
- `sales_domain_checks`: whether a domain accepts mail, checked at most once a day.

Changed, additively: `sales_leads` gains `org_id` (its organization) and `moved` (why the
person may have moved, or empty).

Organizations that never import again, never mark an organization and never use
campaigns see no change: the new filters on sending only stop people at an organization
or domain someone marked do not contact. Forward-only.

Revision ID: t_0064
Revises: t_0063
Create Date: 2026-12-01
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0064"
down_revision: str | None = "t_0063"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.sales_orgs (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL,
    name_key text NOT NULL,
    domain text NOT NULL DEFAULT '',
    do_not_contact boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT sales_orgs_keyed CHECK (domain <> '' OR name_key <> '')
);
CREATE UNIQUE INDEX sales_orgs_domain_once ON public.sales_orgs (tenant_id, domain)
    WHERE domain <> '';
CREATE UNIQUE INDEX sales_orgs_name_once ON public.sales_orgs (tenant_id, name_key)
    WHERE domain = '';

ALTER TABLE public.sales_leads ADD COLUMN org_id uuid
    REFERENCES public.sales_orgs (id) ON DELETE SET NULL;
ALTER TABLE public.sales_leads ADD COLUMN moved text NOT NULL DEFAULT '';
CREATE INDEX sales_leads_org_idx ON public.sales_leads (tenant_id, org_id)
    WHERE org_id IS NOT NULL;

CREATE TABLE public.sales_domain_blocks (
    tenant_id uuid NOT NULL,
    domain text NOT NULL,
    created_by uuid,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, domain)
);

CREATE TABLE public.sales_mapping_profiles (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL,
    signature text NOT NULL,
    headers jsonb NOT NULL,
    mapping jsonb NOT NULL,
    approved_by uuid,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT sales_mapping_profiles_once UNIQUE (tenant_id, name)
);

CREATE TABLE public.sales_import_batches (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    origin text NOT NULL CONSTRAINT sales_import_batches_origin
        CHECK (origin IN ('leads', 'campaigns', 'imports')),
    filename text NOT NULL DEFAULT '',
    source_name text NOT NULL DEFAULT '',
    signature text NOT NULL DEFAULT '',
    profile_id uuid REFERENCES public.sales_mapping_profiles (id) ON DELETE SET NULL,
    campaign_id uuid REFERENCES public.sales_campaigns (id) ON DELETE SET NULL,
    state text NOT NULL CONSTRAINT sales_import_batches_state
        CHECK (state IN ('preview', 'applied')),
    counts jsonb NOT NULL DEFAULT '{}'::jsonb,
    headers jsonb NOT NULL DEFAULT '[]'::jsonb,
    mapping jsonb NOT NULL DEFAULT '[]'::jsonb,
    structure_note text NOT NULL DEFAULT '',
    diff jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_by uuid,
    created_at timestamptz NOT NULL,
    applied_by uuid,
    applied_at timestamptz
);
CREATE INDEX sales_import_batches_idx
    ON public.sales_import_batches (tenant_id, created_at DESC);

CREATE TABLE public.sales_lead_sources (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    lead_id uuid NOT NULL REFERENCES public.sales_leads (id) ON DELETE CASCADE,
    batch_id uuid NOT NULL REFERENCES public.sales_import_batches (id) ON DELETE CASCADE,
    field text NOT NULL,
    source_value text NOT NULL DEFAULT '',
    normalised_value text NOT NULL DEFAULT '',
    certainty text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    CONSTRAINT sales_lead_sources_once UNIQUE (batch_id, lead_id, field)
);
CREATE INDEX sales_lead_sources_lead_idx ON public.sales_lead_sources (tenant_id, lead_id);

CREATE TABLE public.sales_domain_checks (
    tenant_id uuid NOT NULL,
    domain text NOT NULL,
    checked_on date NOT NULL,
    accepts boolean NOT NULL,
    PRIMARY KEY (tenant_id, domain, checked_on)
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
