"""Job store, tenant work items and dead letters (blueprint 05a §2, ADR-005).

The scheduler owns schedules here; Taskiq only executes. `tenant_work_item` is how workers
learn that a tenant has due work without opening every tenant database. Unscheduling never
deletes a trigger.

Revision ID: pl_0002
Revises: pl_0001
Create Date: 2026-11-19
"""

from collections.abc import Sequence

from alembic import op

revision: str = "pl_0002"
down_revision: str | None = "pl_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.job_definition (
    id uuid PRIMARY KEY,
    code varchar(128) NOT NULL UNIQUE,
    module varchar(128) NOT NULL,
    handler_key varchar(256) NOT NULL,
    is_active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    modified_at timestamptz NOT NULL DEFAULT now(),
    concurrency_token varchar(64) NOT NULL DEFAULT md5(random()::text)
);

CREATE TABLE public.job_trigger (
    id uuid PRIMARY KEY,
    job_definition_id uuid NOT NULL REFERENCES public.job_definition(id),
    -- NULL: platform-wide; the job runs once per pass and fans out itself.
    tenant_id uuid,
    kind smallint NOT NULL CONSTRAINT job_trigger_kind CHECK (kind IN (1, 2)),
    -- Recurring triggers use a fixed interval in seconds or a cron expression.
    cron_expression varchar(128),
    interval_seconds integer CONSTRAINT job_trigger_interval CHECK (interval_seconds > 0),
    run_at timestamptz,
    time_zone varchar(64) NOT NULL DEFAULT 'UTC',
    payload jsonb,
    misfire_policy smallint NOT NULL DEFAULT 2
        CONSTRAINT job_trigger_misfire CHECK (misfire_policy IN (1, 2, 3)),
    next_fire_at timestamptz,
    state varchar(32) NOT NULL DEFAULT 'scheduled'
        CONSTRAINT job_trigger_state CHECK (state IN ('scheduled', 'paused', 'unscheduled')),
    lease_owner varchar(128),
    lease_expires_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    modified_at timestamptz NOT NULL DEFAULT now(),
    concurrency_token varchar(64) NOT NULL DEFAULT md5(random()::text),
    CONSTRAINT job_trigger_one_shot CHECK (kind <> 1 OR run_at IS NOT NULL),
    CONSTRAINT job_trigger_recurring CHECK (
        kind <> 2 OR cron_expression IS NOT NULL OR interval_seconds IS NOT NULL)
);
CREATE INDEX job_trigger_due_idx ON public.job_trigger (next_fire_at) WHERE state = 'scheduled';
CREATE UNIQUE INDEX job_trigger_recurring_once ON public.job_trigger (
    job_definition_id, coalesce(tenant_id, '00000000-0000-0000-0000-000000000000'::uuid))
    WHERE kind = 2 AND state <> 'unscheduled';

CREATE TABLE public.job_fire (
    id uuid PRIMARY KEY,
    trigger_id uuid NOT NULL REFERENCES public.job_trigger(id),
    tenant_id uuid,
    scheduled_for timestamptz NOT NULL,
    fired_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    state varchar(16) NOT NULL DEFAULT 'running'
        CONSTRAINT job_fire_state CHECK (state IN ('running', 'succeeded', 'failed', 'misfired')),
    attempt_count integer NOT NULL DEFAULT 1,
    error varchar(1024)
);
CREATE INDEX job_fire_trigger_idx ON public.job_fire (trigger_id, fired_at);

CREATE TABLE public.job_tenant_binding (
    id uuid PRIMARY KEY,
    job_definition_id uuid NOT NULL REFERENCES public.job_definition(id),
    tenant_id uuid NOT NULL,
    is_enabled boolean NOT NULL DEFAULT true,
    modified_at timestamptz NOT NULL DEFAULT now(),
    concurrency_token varchar(64) NOT NULL DEFAULT md5(random()::text),
    CONSTRAINT job_tenant_binding_once UNIQUE (job_definition_id, tenant_id)
);

CREATE TABLE public.tenant_work_item (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    kind varchar(32) NOT NULL
        CONSTRAINT tenant_work_item_kind CHECK (kind IN ('outbox', 'workflow', 'retention')),
    due_at timestamptz NOT NULL,
    worker_slot integer NOT NULL DEFAULT 0,
    claim_id varchar(32),
    claim_expires_at timestamptz,
    CONSTRAINT tenant_work_item_once UNIQUE (tenant_id, kind)
);
CREATE INDEX tenant_work_item_due_idx ON public.tenant_work_item (due_at, worker_slot);

CREATE TABLE public.dead_letter (
    id uuid PRIMARY KEY,
    source varchar(16) NOT NULL
        CONSTRAINT dead_letter_source CHECK (source IN ('outbox', 'inbox', 'job', 'workflow')),
    message_type varchar(128) NOT NULL,
    payload jsonb NOT NULL,
    tenant_id uuid,
    attempt_count integer NOT NULL,
    last_error varchar(1024),
    created_at timestamptz NOT NULL DEFAULT now(),
    replayed_at timestamptz,
    replayed_by varchar(200)
);

GRANT SELECT, INSERT, UPDATE, DELETE ON public.job_definition, public.job_trigger,
    public.job_fire, public.job_tenant_binding, public.tenant_work_item, public.dead_letter
    TO connect_app;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
