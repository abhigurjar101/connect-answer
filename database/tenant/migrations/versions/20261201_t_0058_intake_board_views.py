"""The work board's saved views move from the browser to the server (owner decision of
1 December 2026).

New table `intake_board_views`: one row for each view a person saved on the Intake order
board. Its name, the board filters it applies as JSON (the same keys as the board's query:
days received, assignee, statuses, tags, payers, order types, confidence, patient kind and
queue; never the search text, which may hold a patient's name), and whether the whole team
sees it. Only its owner changes or deletes it. No patient data, so nothing is sealed.
Forward-only.

Revision ID: t_0058
Revises: t_0057
Create Date: 2026-12-01
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0058"
down_revision: str | None = "t_0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.intake_board_views (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    name text NOT NULL CONSTRAINT intake_board_views_name
        CHECK (char_length(name) BETWEEN 1 AND 60),
    filters jsonb NOT NULL DEFAULT '{}',
    shared boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT intake_board_views_owner_name UNIQUE (tenant_id, owner_id, name)
);
CREATE INDEX intake_board_views_shared ON public.intake_board_views (tenant_id)
    WHERE shared;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
