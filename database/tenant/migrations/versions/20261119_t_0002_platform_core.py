"""Platform tables every tenant database carries: dead letters and idempotency records.

`idempotency_record` keeps the request hash and the original answer, so a repeat with the
same key returns the original result and a different payload under the same key is a 409
(blueprint 16 §3; decision D12).

Revision ID: t_0002
Revises: t_0001
Create Date: 2026-11-19
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0002"
down_revision: str | None = "t_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.dead_letter (
    id uuid PRIMARY KEY,
    source varchar(16) NOT NULL
        CONSTRAINT dead_letter_source CHECK (source IN ('outbox', 'inbox', 'job', 'workflow')),
    message_type varchar(128) NOT NULL,
    payload jsonb NOT NULL,
    attempt_count integer NOT NULL,
    last_error varchar(1024),
    created_at timestamptz NOT NULL DEFAULT now(),
    replayed_at timestamptz,
    replayed_by varchar(200)
);

CREATE TABLE public.idempotency_record (
    id uuid PRIMARY KEY,
    scope varchar(128) NOT NULL,
    key varchar(256) NOT NULL,
    request_hash varchar(64) NOT NULL,
    status varchar(16) NOT NULL DEFAULT 'in_progress'
        CONSTRAINT idempotency_record_status CHECK (status IN ('in_progress', 'completed')),
    response_status smallint,
    response_body jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    expires_at timestamptz NOT NULL,
    CONSTRAINT idempotency_record_once UNIQUE (scope, key)
);
CREATE INDEX idempotency_record_expiry_idx ON public.idempotency_record (expires_at);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
