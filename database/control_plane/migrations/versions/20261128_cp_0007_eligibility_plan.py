"""The plan row for Eligibility, a service Connect Answer switches on per client.

Eligibility can be used by a client with or without Intake. Like Intake it has no listed
price: what a client pays is agreed with that client (its checks are metered), and
Connect Answer switches it on for them in the admin portal. The row exists because every
subscription points at a plan. Its price is zero and nothing is charged through it.

Revision ID: cp_0007
Revises: cp_0006
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "cp_0007"
down_revision: str | None = "cp_0006"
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
            " VALUES (CAST(:id AS uuid), 'eligibility', 'Eligibility (Eligibility checks)',"
            " 'Eligibility checks with the payers. Switched on per client. No listed price.',"
            " 0, 0, 120, 'employee', now()) ON CONFLICT (key) DO NOTHING"
        ).bindparams(id="a2000000-0000-4000-8000-000000000003")
    )
    op.execute(sa.text("ALTER TABLE public.billing_plans FORCE ROW LEVEL SECURITY"))


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
