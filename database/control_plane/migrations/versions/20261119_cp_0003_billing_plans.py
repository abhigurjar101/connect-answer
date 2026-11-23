"""The billing plans the shared database seeded (revisions 0011 and 0013).

The baseline is schema only, so a new control plane had no plans: staff could not set a plan
and no one could hire Sam. Existing rows (copied by the split) are kept as they are.

Revision ID: cp_0003
Revises: cp_0002
Create Date: 2026-11-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "cp_0003"
down_revision: str | None = "cp_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PLACEHOLDER = "Placeholder. Set the real name and price."
_PLANS = (
    # id, key, name, description, monthly price in cents, trial days, sort, kind
    ("a1000000-0000-4000-8000-000000000001", "starter", "Starter", _PLACEHOLDER, 29900, 14, 10,
     "organization"),
    ("a1000000-0000-4000-8000-000000000002", "business", "Business", _PLACEHOLDER, 79900, 14, 20,
     "organization"),
    ("a1000000-0000-4000-8000-000000000003", "enterprise", "Enterprise", _PLACEHOLDER, 199900,
     14, 30, "organization"),
    ("a2000000-0000-4000-8000-000000000001", "outbound_sales", "Sam (Outbound Sales)",
     "Outbound Sales AI employee, per month.", 80000, 0, 100, "employee"),
)  # fmt: skip


def upgrade() -> None:
    # Row-level security is forced on the table and it has no insert policy, so even its
    # owner cannot add a row. Lift the force for these inserts, inside this transaction.
    op.execute(sa.text("ALTER TABLE public.billing_plans NO FORCE ROW LEVEL SECURITY"))
    for plan_id, key, name, description, price, trial, sort, kind in _PLANS:
        op.execute(
            sa.text(
                "INSERT INTO public.billing_plans (id, key, name, description,"
                " monthly_price_cents, trial_days, sort, kind, updated_at)"
                " VALUES (CAST(:id AS uuid), :key, :name, :description, :price, :trial, :sort,"
                " :kind, now()) ON CONFLICT (key) DO NOTHING"
            ).bindparams(
                id=plan_id,
                key=key,
                name=name,
                description=description,
                price=price,
                trial=trial,
                sort=sort,
                kind=kind,
            )
        )
    op.execute(sa.text("ALTER TABLE public.billing_plans FORCE ROW LEVEL SECURITY"))


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
