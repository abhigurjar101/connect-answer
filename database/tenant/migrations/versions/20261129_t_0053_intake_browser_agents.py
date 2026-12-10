"""Intake's browser agents: versions, run history and how long runs are kept.

New table `intake_browser_agents`: one row per version of a client's browser agent. The
definition (allowed hosts, start address, page map, steps, inputs) is business data about
a website, never patient data, so it is a plain `definition` column. Only one version of
an agent is approved at a time.

New table `intake_browser_runs`: one row per run. Plain columns carry no page text and no
inputs: when, which version, who or what started it, the outcome, the failed step's key,
the worker's safe words, the duration and the screenshots' file keys. What the run read
into named outputs may be patient data and is sealed in `outputs_sealed`.

New table `intake_browser_settings`: how many days runs are kept. Forward-only.

Revision ID: t_0053
Revises: t_0052
Create Date: 2026-11-29
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0053"
down_revision: str | None = "t_0052"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.intake_browser_agents (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    agent_id uuid NOT NULL,
    version integer NOT NULL CONSTRAINT intake_browser_agents_version CHECK (version >= 1),
    name text NOT NULL,
    system text NOT NULL CONSTRAINT intake_browser_agents_system
        CHECK (system IN ('bonafide', 'mycgs', 'noridian', 'parachute', 'payer_portal',
                          'other')),
    purpose text NOT NULL CONSTRAINT intake_browser_agents_purpose
        CHECK (purpose IN ('same_or_similar', 'eligibility', 'fax_pull', 'order_entry',
                           'custom')),
    status text NOT NULL CONSTRAINT intake_browser_agents_status
        CHECK (status IN ('draft', 'approved', 'retired')),
    enabled boolean NOT NULL DEFAULT false,
    writes_data boolean NOT NULL DEFAULT false,
    placeholder boolean NOT NULL DEFAULT false,
    template text NOT NULL DEFAULT '',
    definition jsonb NOT NULL,
    created_by uuid,
    created_at timestamptz NOT NULL,
    approved_by uuid,
    approved_at timestamptz,
    updated_at timestamptz NOT NULL,
    CONSTRAINT intake_browser_agents_one_version UNIQUE (tenant_id, agent_id, version),
    CONSTRAINT intake_browser_agents_enabled_approved CHECK (NOT enabled OR status = 'approved')
);
CREATE UNIQUE INDEX intake_browser_agents_one_approved
    ON public.intake_browser_agents (tenant_id, agent_id) WHERE status = 'approved';
CREATE UNIQUE INDEX intake_browser_agents_one_draft
    ON public.intake_browser_agents (tenant_id, agent_id) WHERE status = 'draft';

CREATE TABLE public.intake_browser_runs (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    agent_id uuid NOT NULL,
    agent_name text NOT NULL,
    version integer NOT NULL,
    trigger text NOT NULL CONSTRAINT intake_browser_runs_trigger
        CHECK (trigger IN ('case_step', 'person', 'test')),
    case_id uuid,
    user_id uuid,
    started_at timestamptz NOT NULL,
    duration_ms integer NOT NULL,
    outcome text NOT NULL CONSTRAINT intake_browser_runs_outcome
        CHECK (outcome IN ('done', 'failed', 'not_connected', 'unknown')),
    failed_step text NOT NULL DEFAULT '',
    failed_key text NOT NULL DEFAULT '',
    problem text NOT NULL DEFAULT '',
    screenshots jsonb NOT NULL DEFAULT '[]',
    steps_done jsonb NOT NULL DEFAULT '[]',
    outputs_sealed bytea
);
CREATE INDEX intake_browser_runs_agent ON public.intake_browser_runs
    (tenant_id, agent_id, started_at DESC);
CREATE INDEX intake_browser_runs_started ON public.intake_browser_runs (tenant_id, started_at);

CREATE TABLE public.intake_browser_settings (
    tenant_id uuid PRIMARY KEY,
    retention_days integer NOT NULL CONSTRAINT intake_browser_settings_days
        CHECK (retention_days BETWEEN 1 AND 3650),
    updated_by uuid,
    updated_at timestamptz NOT NULL
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
