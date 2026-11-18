"""Baseline of the tenant database, split from the former shared database.

The schema is `database/tenant/schema/baseline.sql`, taken from the shared database at
revision 20261118_0021. No row-level security and no grants: the database itself is the boundary, and the migration runner grants the tenant's own roles.

Revision ID: t_0001
Revises:
Create Date: 2026-11-19
"""

from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = "t_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = Path(__file__).resolve().parents[2] / "schema" / "baseline.sql"


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    # Forward-only (ADR-007): a baseline is never rolled back; restore from backup instead.
    raise NotImplementedError("baselines are not reversible")
