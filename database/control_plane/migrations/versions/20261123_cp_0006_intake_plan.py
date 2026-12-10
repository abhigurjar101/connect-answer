"""The plan row for the Intake employee.

Intake has no listed price: what a client pays is agreed with that client, and Connect
Answer switches it on for them in the admin portal. The row exists because every
subscription points at a plan. Its price is zero and nothing is charged through it.

Revision ID: cp_0006
Revises: cp_0005
Create Date: 2026-11-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "cp_0006"
down_revision: str | None = "cp_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Row-level security is forced on the table and it has no insert policy, so even its
    # owner cannot add a row. Lift the force for this insert, inside this transaction.
    op.execute(sa.text("ALTER TABLE public.billing_plans NO FORCE ROW LEVEL SECURITY"))
    op.execute(
        sa.text(
            "INSERT INTO public.billing_plans (id, key, name, description,"
            " monthly_price_cents, trial_days, sort, kind, updated_at)"
            " VALUES (CAST(:id AS uuid), 'intake', 'Intake (Order Intake)',"
            " 'Order Intake AI employee. Switched on per client. No listed price.',"
            " 0, 0, 110, 'employee', now()) ON CONFLICT (key) DO NOTHING"
        ).bindparams(id="a2000000-0000-4000-8000-000000000002")
    )
    op.execute(sa.text("ALTER TABLE public.billing_plans FORCE ROW LEVEL SECURITY"))


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
