"""The data loader (wave 7, step 2): load runs, their problems, and what was loaded.

New tables, named for the tool:

- `loader_runs`: one validate, load or reconcile run of a load folder, its status and its
  counts per kind. No row's values.
- `loader_problems`: a run's problems: kind, row number, field and why, never a value.
- `loader_entries`: each record the loader made, by kind and `legacy_id`, with keyed
  fingerprints of the row it came from and of the record as the loader left it, so a
  second load changes nothing that is the same and nothing someone else changed.

A loaded record carries `source` "legacy": directory people and places and contacts may now
say so, and contact links gain `source` and `legacy_id`. Forward-only.

Revision ID: t_0044
Revises: t_0043
Create Date: 2026-11-28
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0044"
down_revision: str | None = "t_0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.loader_runs (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    mode text NOT NULL CONSTRAINT loader_runs_mode
        CHECK (mode IN ('validate', 'load', 'reconcile')),
    status text NOT NULL CONSTRAINT loader_runs_status
        CHECK (status IN ('planned', 'validating', 'validated', 'loading', 'done', 'failed',
                          'cancelled')),
    folder text NOT NULL,
    source_system text NOT NULL DEFAULT '',
    manifest_sha256 text NOT NULL DEFAULT '',
    counts jsonb NOT NULL DEFAULT '{}',
    problem_count integer NOT NULL DEFAULT 0,
    message text NOT NULL DEFAULT '',
    run_by text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    finished_at timestamptz
);
CREATE INDEX loader_runs_list_idx ON public.loader_runs (tenant_id, created_at DESC);

CREATE TABLE public.loader_problems (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL REFERENCES public.loader_runs (id),
    seq bigint GENERATED ALWAYS AS IDENTITY,
    kind text NOT NULL,
    row_number integer NOT NULL CONSTRAINT loader_problems_row CHECK (row_number >= 0),
    field text NOT NULL DEFAULT '',
    reason text NOT NULL CONSTRAINT loader_problems_reason CHECK (reason <> '')
);
CREATE INDEX loader_problems_run_idx ON public.loader_problems (tenant_id, run_id, seq);

CREATE TABLE public.loader_entries (
    tenant_id uuid NOT NULL,
    kind text NOT NULL,
    legacy_id text NOT NULL CONSTRAINT loader_entries_legacy_id CHECK (legacy_id <> ''),
    record_id uuid NOT NULL,
    row_hash text NOT NULL,
    record_stamp text NOT NULL,
    run_id uuid NOT NULL REFERENCES public.loader_runs (id),
    loaded_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, kind, legacy_id)
);

ALTER TABLE public.directory_people DROP CONSTRAINT directory_people_source;
ALTER TABLE public.directory_people ADD CONSTRAINT directory_people_source
    CHECK (source IN ('person', 'intake', 'legacy'));
ALTER TABLE public.directory_places DROP CONSTRAINT directory_places_source;
ALTER TABLE public.directory_places ADD CONSTRAINT directory_places_source
    CHECK (source IN ('person', 'intake', 'legacy'));
ALTER TABLE public.contacts_people DROP CONSTRAINT contacts_people_source;
ALTER TABLE public.contacts_people ADD CONSTRAINT contacts_people_source
    CHECK (source IN ('person', 'intake', 'legacy'));

ALTER TABLE public.contacts_links
    ADD COLUMN source text NOT NULL DEFAULT 'person'
        CONSTRAINT contacts_links_source CHECK (source IN ('person', 'legacy')),
    ADD COLUMN legacy_id text;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
