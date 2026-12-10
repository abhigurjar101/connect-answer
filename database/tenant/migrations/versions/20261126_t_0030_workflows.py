"""The shared workflow runtime (wave 2, step 4).

New tables, nothing renamed:

- `workflows_definitions`: one version of a record type's workflow (owner module, record
  type, name, version, state draft, approved or retired with who and when, its stages and
  allowed moves as JSON, origin, `source` and `legacy_id`). The database refuses two
  versions with one number and two approved versions of one record type.
- `workflows_definition_history`: every change to a definition.
- `workflows_instances`: one running instance per record (record type and id, no key to
  the owner's table): the version it follows, its stage and since when, and a freeze with
  its reason, who and when. One instance per record.
- `workflows_instance_history`: every start, move, freeze and unfreeze, with from, to,
  when, who (a person, an AI employee, a timer, or the runtime itself) and why.

No row is written here. Each tenant's workflow of a kind is installed from its owner's
default the first time it is used (an order made or moved, an Intake case started or moved,
the workflows list opened), and an order made before this step gets its instance on its
first move, so the defaults live in one place, the owner's code.

Revision ID: t_0030
Revises: t_0029
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0030"
down_revision: str | None = "t_0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATES = "('draft', 'approved', 'retired')"

_SQL = f"""
CREATE TABLE public.workflows_definitions (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    owner text NOT NULL,
    record_type text NOT NULL,
    name text NOT NULL,
    version integer NOT NULL CONSTRAINT workflows_definitions_version CHECK (version >= 1),
    state text NOT NULL CONSTRAINT workflows_definitions_state CHECK (state IN {_STATES}),
    stages jsonb NOT NULL,
    moves jsonb NOT NULL,
    origin text NOT NULL
        CONSTRAINT workflows_definitions_origin CHECK (origin IN ('person', 'employee', 'system')),
    proposed_by text NOT NULL DEFAULT '',
    note text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    updated_by uuid,
    approved_at timestamptz,
    approved_by uuid,
    retired_at timestamptz,
    retired_by uuid,
    retire_reason text NOT NULL DEFAULT '',
    source text NOT NULL
        CONSTRAINT workflows_definitions_source CHECK (source IN ('person', 'default', 'legacy')),
    legacy_id text,
    CONSTRAINT workflows_definitions_proposed CHECK ((origin = 'employee') = (proposed_by <> '')),
    CONSTRAINT workflows_definitions_approved
        CHECK (state <> 'approved' OR approved_at IS NOT NULL),
    CONSTRAINT workflows_definitions_retired CHECK ((state = 'retired') = (retired_at IS NOT NULL)),
    CONSTRAINT workflows_definitions_version_unique UNIQUE (tenant_id, record_type, version)
);
CREATE UNIQUE INDEX workflows_definitions_current_idx
    ON public.workflows_definitions (tenant_id, record_type) WHERE state = 'approved';
CREATE INDEX workflows_definitions_changed_idx
    ON public.workflows_definitions (tenant_id, updated_at DESC);

CREATE TABLE public.workflows_definition_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    definition_id uuid NOT NULL REFERENCES public.workflows_definitions (id),
    at timestamptz NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    action text NOT NULL CONSTRAINT workflows_definition_history_action CHECK (action IN
        ('installed', 'created', 'proposed', 'changed', 'approved', 'superseded', 'retired')),
    state text NOT NULL
        CONSTRAINT workflows_definition_history_state CHECK (state IN {_STATES}),
    by_user uuid,
    by_employee text NOT NULL DEFAULT '',
    note text NOT NULL DEFAULT ''
);
CREATE INDEX workflows_definition_history_definition_idx
    ON public.workflows_definition_history (tenant_id, definition_id, at, seq);

CREATE TABLE public.workflows_instances (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    definition_id uuid NOT NULL REFERENCES public.workflows_definitions (id),
    definition_version integer NOT NULL,
    owner text NOT NULL,
    record_type text NOT NULL,
    record_id uuid NOT NULL,
    stage text NOT NULL,
    entered_at timestamptz NOT NULL,
    frozen boolean NOT NULL DEFAULT false,
    frozen_reason text NOT NULL DEFAULT '',
    frozen_by uuid,
    frozen_at timestamptz,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    source text NOT NULL
        CONSTRAINT workflows_instances_source CHECK (source IN ('owner', 'backfill', 'legacy')),
    legacy_id text,
    CONSTRAINT workflows_instances_frozen CHECK (frozen = (frozen_at IS NOT NULL)),
    CONSTRAINT workflows_instances_record_unique UNIQUE (tenant_id, record_type, record_id)
);
CREATE INDEX workflows_instances_stage_idx
    ON public.workflows_instances (tenant_id, definition_id, stage, entered_at);
CREATE INDEX workflows_instances_list_idx
    ON public.workflows_instances (tenant_id, record_type, stage, entered_at);

CREATE TABLE public.workflows_instance_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    instance_id uuid NOT NULL REFERENCES public.workflows_instances (id),
    action text NOT NULL CONSTRAINT workflows_instance_history_action
        CHECK (action IN ('started', 'moved', 'synced', 'frozen', 'unfrozen')),
    from_stage text,
    to_stage text NOT NULL,
    at timestamptz NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    origin text NOT NULL CONSTRAINT workflows_instance_history_origin
        CHECK (origin IN ('person', 'employee', 'timer', 'system')),
    by_user uuid,
    by_employee text NOT NULL DEFAULT '',
    reason text NOT NULL DEFAULT ''
);
CREATE INDEX workflows_instance_history_instance_idx
    ON public.workflows_instance_history (tenant_id, instance_id, at, seq);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
