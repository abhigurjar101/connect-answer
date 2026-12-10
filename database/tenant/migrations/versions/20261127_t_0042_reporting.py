"""Reporting (wave 6, step 3): saved views and dashboards.

New tables, named for the module; no report's rows are ever stored:

- `reporting_saved_views`: a person's report, parameters, columns and sort, by name.
  One name per person.
- `reporting_dashboards`: a person's list of counter tiles, optionally shared with the
  organization.

Forward-only.

Revision ID: t_0042
Revises: t_0041
Create Date: 2026-11-27
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0042"
down_revision: str | None = "t_0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.reporting_saved_views (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    report_id text NOT NULL
        CONSTRAINT reporting_saved_views_report CHECK (report_id ~ '^[a-z][a-z0-9_.]{2,80}$'),
    name text NOT NULL CONSTRAINT reporting_saved_views_name CHECK (name <> ''),
    params jsonb NOT NULL DEFAULT '{}',
    columns jsonb NOT NULL DEFAULT '[]',
    sort text NOT NULL DEFAULT '',
    descending boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    source text NOT NULL DEFAULT 'person'
        CONSTRAINT reporting_saved_views_source CHECK (source IN ('person', 'legacy')),
    legacy_id text
);
CREATE UNIQUE INDEX reporting_saved_views_one_name
    ON public.reporting_saved_views (tenant_id, user_id, lower(name));

CREATE TABLE public.reporting_dashboards (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    owner_user_id uuid NOT NULL,
    name text NOT NULL CONSTRAINT reporting_dashboards_name CHECK (name <> ''),
    shared boolean NOT NULL DEFAULT false,
    tiles jsonb NOT NULL DEFAULT '[]',
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    source text NOT NULL DEFAULT 'person'
        CONSTRAINT reporting_dashboards_source CHECK (source IN ('person', 'legacy')),
    legacy_id text
);
CREATE INDEX reporting_dashboards_owner_idx
    ON public.reporting_dashboards (tenant_id, owner_user_id);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
