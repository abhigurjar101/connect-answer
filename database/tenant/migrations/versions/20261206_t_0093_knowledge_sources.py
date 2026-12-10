"""The organization's own knowledge: its source registry, its policy passages, rule proposals
made from a policy, golden cases, and which library updates it has read. Owned by
`modules/knowledge`. Private to the organization: nothing here is shared with the platform
library (pl_0009) or another organization.

- `knowledge_org_sources`: an SOP, spreadsheet, contract or payer policy the organization
  holds: title, kind, owner, scope (payers, HCPCS codes, jurisdictions, order types,
  branches), effective dates, the next review, review status (draft, in review, approved,
  retired), version, the linked document (by id, kept by `documents`) and its text.
- `knowledge_org_source_history`: every registration, change and review step. Only added.
- `knowledge_org_passages`: an approved source's text in passages for policy search, with an
  embedding as `real[]` (cast to `vector` by the pgvector adapter when installed).
- `knowledge_rule_proposals`: policy checks the assistant proposed from an approved policy,
  each requirement with its exact quote; the regression run over the golden cases; and the
  rule set id once sent to `rules` as a draft.
- `knowledge_golden_cases`: facts and the verdict a person expects (pass, fail, review).
  Synthetic or de-identified facts only.
- `knowledge_update_reads`: the library changes the organization marked read.

Revision ID: t_0093
Revises: t_0092
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0093"
down_revision: str | None = "t_0091"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.knowledge_org_sources (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    title varchar(300) NOT NULL,
    kind varchar(20) NOT NULL
        CHECK (kind IN ('sop', 'spreadsheet', 'contract', 'payer_policy', 'other')),
    review_status varchar(12) NOT NULL
        CHECK (review_status IN ('draft', 'in_review', 'approved', 'retired')),
    version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    owner_user_id uuid,
    owner_name varchar(200) NOT NULL DEFAULT '',
    scope jsonb NOT NULL DEFAULT '{}'::jsonb,
    effective_from date,
    effective_to date,
    next_review_on date,
    document_id uuid,
    text text NOT NULL DEFAULT '',
    reviewed_by uuid,
    reviewed_at timestamptz,
    note varchar(1000) NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    created_by uuid NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid NOT NULL,
    CONSTRAINT knowledge_org_sources_dates
        CHECK (effective_to IS NULL OR effective_from IS NULL OR effective_to >= effective_from)
);
CREATE INDEX knowledge_org_sources_list_idx
    ON public.knowledge_org_sources (tenant_id, review_status, updated_at DESC);

CREATE TABLE public.knowledge_org_source_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    source_id uuid NOT NULL REFERENCES public.knowledge_org_sources (id),
    at timestamptz NOT NULL,
    by_user uuid NOT NULL,
    action varchar(40) NOT NULL,
    version integer NOT NULL,
    note varchar(1000) NOT NULL DEFAULT ''
);
CREATE INDEX knowledge_org_source_history_idx
    ON public.knowledge_org_source_history (tenant_id, source_id, at);

CREATE TABLE public.knowledge_org_passages (
    key varchar(300) PRIMARY KEY,
    tenant_id uuid NOT NULL,
    source_id uuid NOT NULL REFERENCES public.knowledge_org_sources (id),
    ordinal integer NOT NULL,
    title varchar(300) NOT NULL DEFAULT '',
    text text NOT NULL,
    citation varchar(500) NOT NULL DEFAULT '',
    hcpcs text[] NOT NULL DEFAULT '{}',
    payer varchar(100) NOT NULL DEFAULT '',
    jurisdiction varchar(1000) NOT NULL DEFAULT '',
    effective_from date,
    effective_to date,
    embedding real[] NOT NULL DEFAULT '{}'
);
CREATE INDEX knowledge_org_passages_source_idx
    ON public.knowledge_org_passages (tenant_id, source_id);

CREATE TABLE public.knowledge_rule_proposals (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    origin_kind varchar(20) NOT NULL CHECK (origin_kind IN ('library', 'organization')),
    origin_ref varchar(300) NOT NULL,
    origin_title varchar(300) NOT NULL,
    origin_version varchar(100) NOT NULL DEFAULT '',
    name varchar(200) NOT NULL DEFAULT '',
    scope jsonb NOT NULL DEFAULT '{}'::jsonb,
    requirements jsonb NOT NULL DEFAULT '[]'::jsonb,
    dropped jsonb NOT NULL DEFAULT '[]'::jsonb,
    state varchar(12) NOT NULL CHECK (state IN ('draft', 'tested', 'submitted', 'discarded')),
    reader varchar(20) NOT NULL,
    regression jsonb,
    rule_set_id uuid,
    created_at timestamptz NOT NULL,
    created_by uuid NOT NULL,
    updated_at timestamptz NOT NULL,
    submitted_at timestamptz,
    submitted_by uuid,
    note varchar(1000) NOT NULL DEFAULT ''
);
CREATE INDEX knowledge_rule_proposals_list_idx
    ON public.knowledge_rule_proposals (tenant_id, state, updated_at DESC);

CREATE TABLE public.knowledge_golden_cases (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name varchar(200) NOT NULL,
    facts jsonb NOT NULL DEFAULT '{}'::jsonb,
    expected varchar(10) NOT NULL CHECK (expected IN ('pass', 'fail', 'review')),
    hcpcs varchar(5) NOT NULL DEFAULT '',
    payer varchar(100) NOT NULL DEFAULT '',
    active boolean NOT NULL DEFAULT true,
    note varchar(500) NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    created_by uuid NOT NULL
);
CREATE INDEX knowledge_golden_cases_idx ON public.knowledge_golden_cases (tenant_id, name);

CREATE TABLE public.knowledge_update_reads (
    tenant_id uuid NOT NULL,
    change_id uuid NOT NULL,
    read_at timestamptz NOT NULL,
    read_by uuid NOT NULL,
    PRIMARY KEY (tenant_id, change_id)
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
