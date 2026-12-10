"""GF1: a payer's and a plan's class, read by rules as the shared scope key `payer_class`.

`coverage_payers.payer_class` and `coverage_payer_plans.payer_class` hold a code of the
organization's `payer_class` list (Medicare, Medicare replacement, Medicaid, Medicaid
replacement, commercial, other to start with). Empty means none of its own: a plan then has
its payer's class, and a payer the default read from its record (the Medicare flag, the
additional classification MA or MCD) when the rule runs. No row is changed here, so every
existing rule set and payer reads exactly as before.

Business data only; no patient data. Forward-only.

Revision ID: t_0111
Revises: t_0110
Create Date: 2026-12-09
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0111"
down_revision: str | None = "t_0110"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.coverage_payers
    ADD COLUMN payer_class text NOT NULL DEFAULT '';
ALTER TABLE public.coverage_payer_plans
    ADD COLUMN payer_class text NOT NULL DEFAULT '';
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
