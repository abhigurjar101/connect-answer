"""Intake's activity list accepts the kind `process`.

The `intake_activity_kind` check (t_0009) allowed `done`, `flag`, `info` and `shadow`, but the
domain's `ActivityKind` also has `process`: a line a client's own process caused. PostgreSQL
refused those rows. The check is dropped and made again with all five kinds. Nothing else
changes.

Forward-only.

Revision ID: t_0114
Revises: t_0113
Create Date: 2026-12-09
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0114"
down_revision: str | None = "t_0113"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_activity DROP CONSTRAINT IF EXISTS intake_activity_kind;
ALTER TABLE public.intake_activity ADD CONSTRAINT intake_activity_kind
    CHECK (kind IN ('done', 'flag', 'info', 'shadow', 'process'));
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
