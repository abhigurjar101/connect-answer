"""Platform safety gaps: the recipient gate and patient-record retention.

Sections below are added by each workstream; each says what it adds.

Revision ID: t_0108
Revises: t_0107
Create Date: 2026-12-07
"""


from collections.abc import Sequence

from alembic import op

revision: str = "t_0108"
down_revision: str | None = "t_0107"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# ---- section: safety (recipient gate, patient-record retention) ------------------------------
_SAFETY_SQL = """
-- The recipient check before patient data leaves (C0249). Off for every organization: no row
-- means off. A person's confirmation of a recipient is kept by the address's keyed
-- fingerprint only, never the address.
CREATE TABLE public.messaging_recipient_settings (
    tenant_id uuid PRIMARY KEY,
    check_on boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

CREATE TABLE public.messaging_confirmed_recipients (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    channel text NOT NULL CONSTRAINT messaging_confirmed_recipients_channel
        CHECK (channel IN ('email', 'fax', 'text', 'portal')),
    address_hash bytea NOT NULL,
    confirmed_by uuid NOT NULL,
    confirmed_at timestamptz NOT NULL,
    note text NOT NULL DEFAULT '',
    CONSTRAINT messaging_confirmed_recipients_unique UNIQUE (tenant_id, channel, address_hash)
);

-- Patient-record retention (C0533). Off for every organization: no row means off. The
-- policy's years per record kind start as a draft marked "needs your review". A run only
-- lists records past retention; with the switch on it marks them for a person to approve,
-- and nothing is ever deleted without a person approving the batch.
CREATE TABLE public.contacts_retention_settings (
    tenant_id uuid PRIMARY KEY,
    job_on boolean NOT NULL DEFAULT false,
    years jsonb NOT NULL DEFAULT '{}'::jsonb,
    reviewed_by uuid,
    reviewed_at timestamptz,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

CREATE TABLE public.contacts_retention_marks (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    batch_id uuid NOT NULL,
    record_kind text NOT NULL CONSTRAINT contacts_retention_marks_kind
        CHECK (length(record_kind) BETWEEN 1 AND 40),
    record_id uuid NOT NULL,
    last_activity timestamptz NOT NULL,
    marked_at timestamptz NOT NULL,
    state text NOT NULL CONSTRAINT contacts_retention_marks_state
        CHECK (state IN ('marked', 'archived', 'kept')),
    decided_by uuid,
    decided_at timestamptz,
    CONSTRAINT contacts_retention_marks_unique UNIQUE (tenant_id, record_kind, record_id)
);
CREATE INDEX contacts_retention_marks_batch ON public.contacts_retention_marks (tenant_id, batch_id);
"""


def upgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql(_SAFETY_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
