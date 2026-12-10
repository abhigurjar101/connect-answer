"""Faxes arriving by email: how far the mailbox has been read, and what was already taken.

`intake_inbox_seen` holds one row per attachment taken and one per document content, so the
same fax is never opened twice: not when the mailbox is read again, and not when the same
document is sent a second time.

Revision ID: t_0010
Revises: t_0009
Create Date: 2026-11-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0010"
down_revision: str | None = "t_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_agents ADD COLUMN inbox_checked_at timestamptz;

CREATE TABLE public.intake_inbox_seen (
    tenant_id uuid NOT NULL,
    key text NOT NULL,
    fax_id uuid NOT NULL REFERENCES public.intake_faxes(id) ON DELETE CASCADE,
    seen_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, key)
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
