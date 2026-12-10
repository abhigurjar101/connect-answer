"""A case started from typed-in fields has no document: `intake_faxes.source` may be `typed`.

The fax row of such a case holds a one-line note, never patient data.

Forward-only.

Revision ID: t_0110
Revises: t_0109
Create Date: 2026-12-08
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0110"
down_revision: str | None = "t_0108"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_faxes DROP CONSTRAINT intake_faxes_source;
ALTER TABLE public.intake_faxes ADD CONSTRAINT intake_faxes_source
    CHECK (source IN ('email', 'upload', 'fax', 'parachute', 'typed'));
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
