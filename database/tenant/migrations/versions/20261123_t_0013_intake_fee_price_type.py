"""Rental or purchase on a fee schedule line.

When an order is created, each item takes rental or purchase from its fee line, when the
line has one and the item does not. The value is a code from the client's `price_type`
list, or empty.

Revision ID: t_0013
Revises: t_0012
Create Date: 2026-11-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0013"
down_revision: str | None = "t_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_fee_lines ADD COLUMN price_type text NOT NULL DEFAULT '';
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
