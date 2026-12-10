"""Resupply employee: the resupply AI employee on top of resupply's programs and cycles
(master prompt v4, workstream 15, release E).

New tables, all named for the module:

- `resupply_employee_settings`: one row per organization: the level (Shadow for a new
  organization), the channels in order, the outbound switch (off until the organization
  switches it on; who and when), who takes hand-offs, and the question set the approved
  questionnaire version is asked through.
- `resupply_employee_attempts`: each ask the employee made, worked out (Shadow) or is
  waiting to make (Suggest), with the contact permission's reason and the consent that
  allowed it. Our own reason lines only.
- `resupply_employee_activity`: what the employee noted on a cycle (due, contacted,
  confirmed, declined, no answer, not now, ordered, handed off, duplicate), once per key.
  Only ever added.
- `resupply_employee_order_keys`: one reorder per patient, period and items; the database
  refuses a second key.

Forward-only.

Revision ID: t_0099
Revises: t_0098
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0099"
down_revision: str | None = "t_0098"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.resupply_employee_settings (
    tenant_id uuid PRIMARY KEY,
    autonomy text NOT NULL DEFAULT 'shadow'
        CONSTRAINT resupply_employee_settings_autonomy
        CHECK (autonomy IN ('shadow', 'suggest', 'automatic')),
    channels text[] NOT NULL DEFAULT ARRAY['text', 'email'],
    outbound_on boolean NOT NULL DEFAULT false,
    outbound_by uuid,
    outbound_at timestamptz,
    handoff_role text NOT NULL DEFAULT ''
        CONSTRAINT resupply_employee_settings_role CHECK (length(handoff_role) <= 60),
    questionnaire_set_id uuid,
    questionnaire_version integer NOT NULL DEFAULT 0,
    updated_at timestamptz,
    updated_by uuid
);

CREATE TABLE public.resupply_employee_attempts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    cycle_id uuid NOT NULL REFERENCES public.resupply_cycles (id),
    contact_id uuid NOT NULL,
    number integer NOT NULL CONSTRAINT resupply_employee_attempts_number CHECK (number >= 1),
    state text NOT NULL CONSTRAINT resupply_employee_attempts_state
        CHECK (state IN ('shadow', 'waiting_approval', 'sent', 'blocked', 'rejected')),
    autonomy text NOT NULL CONSTRAINT resupply_employee_attempts_autonomy
        CHECK (autonomy IN ('shadow', 'suggest', 'automatic')),
    channel text CONSTRAINT resupply_employee_attempts_channel
        CHECK (channel IS NULL OR channel IN ('text', 'email', 'voice')),
    why text NOT NULL DEFAULT ''
        CONSTRAINT resupply_employee_attempts_why CHECK (length(why) <= 300),
    consent_event_id uuid,
    note text NOT NULL DEFAULT ''
        CONSTRAINT resupply_employee_attempts_note CHECK (length(note) <= 300),
    created_at timestamptz NOT NULL,
    decided_by uuid,
    decided_at timestamptz
);
CREATE INDEX resupply_employee_attempts_cycle
    ON public.resupply_employee_attempts (tenant_id, cycle_id, number);
CREATE INDEX resupply_employee_attempts_state
    ON public.resupply_employee_attempts (tenant_id, state, created_at DESC);

CREATE TABLE public.resupply_employee_activity (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT resupply_employee_activity_kind
        CHECK (kind IN ('due', 'contacted', 'confirmed', 'declined', 'no_answer', 'not_now',
                        'ordered', 'handed_off', 'duplicate')),
    cycle_id uuid NOT NULL REFERENCES public.resupply_cycles (id),
    contact_id uuid NOT NULL,
    at timestamptz NOT NULL,
    autonomy text NOT NULL CONSTRAINT resupply_employee_activity_autonomy
        CHECK (autonomy IN ('shadow', 'suggest', 'automatic')),
    dedupe_key text NOT NULL,
    code text NOT NULL DEFAULT ''
        CONSTRAINT resupply_employee_activity_code CHECK (length(code) <= 80),
    CONSTRAINT resupply_employee_activity_once UNIQUE (tenant_id, dedupe_key)
);
CREATE INDEX resupply_employee_activity_at
    ON public.resupply_employee_activity (tenant_id, at DESC);
CREATE INDEX resupply_employee_activity_cycle
    ON public.resupply_employee_activity (tenant_id, cycle_id);

CREATE TABLE public.resupply_employee_order_keys (
    tenant_id uuid NOT NULL,
    key text NOT NULL,
    cycle_id uuid NOT NULL REFERENCES public.resupply_cycles (id),
    contact_id uuid NOT NULL,
    period text NOT NULL,
    codes text[] NOT NULL,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, key)
);

CREATE FUNCTION public.resupply_employee_kept() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'this record cannot be changed' USING ERRCODE = 'restrict_violation';
END;
$$;
CREATE TRIGGER resupply_employee_activity_kept
    BEFORE UPDATE OR DELETE ON public.resupply_employee_activity
    FOR EACH ROW EXECUTE FUNCTION public.resupply_employee_kept();
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
