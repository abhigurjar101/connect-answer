"""The order status form reference, message wording and the record of messages.

`intake_cases.form_reference` is the random reference printed on the order status form
sent to a doctor. It says nothing about the patient. A returned fax that carries it is
filed on that order.

`intake_templates` holds a client's wording for each kind of message and channel. An empty
body means the built-in wording. `version` goes up on each save. The wording holds merge
fields, never patient data.

`intake_messages` records every message Intake sent, tried to send or will send: to whom,
by which channel, which kind, its status and the provider's id. The words are not kept:
the kind and the version of the wording say what was sent. A scheduled message waits here
with `status = 'scheduled'` until `send_at`.

Revision ID: t_0014
Revises: t_0013
Create Date: 2026-11-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0014"
down_revision: str | None = "t_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_cases ADD COLUMN form_reference text NOT NULL DEFAULT '';
CREATE UNIQUE INDEX intake_cases_form_reference ON public.intake_cases (tenant_id, form_reference)
    WHERE form_reference <> '';

CREATE TABLE public.intake_templates (
    tenant_id uuid NOT NULL,
    kind text NOT NULL,
    channel text NOT NULL CONSTRAINT intake_templates_channel CHECK (channel IN ('text', 'email', 'fax')),
    body text NOT NULL DEFAULT '',
    version integer NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, kind, channel)
);

CREATE TABLE public.intake_messages (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    case_id uuid NOT NULL,
    audience text NOT NULL CONSTRAINT intake_messages_audience CHECK (audience IN ('doctor', 'patient', 'payer')),
    channel text NOT NULL CONSTRAINT intake_messages_channel CHECK (channel IN ('text', 'email', 'fax', 'portal')),
    kind text NOT NULL,
    status text NOT NULL CONSTRAINT intake_messages_status CHECK (status IN (
        'scheduled', 'queued', 'sent', 'delivered', 'failed', 'not_connected', 'held',
        'no_consent', 'cancelled'
    )),
    created_at timestamptz NOT NULL,
    send_at timestamptz,
    sent_at timestamptz,
    provider_id text NOT NULL DEFAULT '',
    template_version integer NOT NULL DEFAULT 0,
    attempt integer NOT NULL DEFAULT 0,
    final boolean NOT NULL DEFAULT false,
    key text NOT NULL DEFAULT '',
    scheduled_by uuid,
    problem text NOT NULL DEFAULT ''
);
CREATE INDEX intake_messages_case_idx ON public.intake_messages (tenant_id, case_id, created_at DESC);
CREATE INDEX intake_messages_due_idx ON public.intake_messages (tenant_id, send_at)
    WHERE status = 'scheduled';
CREATE INDEX intake_messages_provider_idx ON public.intake_messages (tenant_id, provider_id)
    WHERE provider_id <> '';
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
