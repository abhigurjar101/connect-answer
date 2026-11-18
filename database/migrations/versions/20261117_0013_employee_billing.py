"""AI employees are paid for monthly, each on its own, beside the organization's plan.

A plan gets a `kind`. A subscription and an invoice get an `item`: empty for the
organization's plan, or the key of the AI employee they are for. An organization can
then hold one subscription per item, and one invoice per item and period.

Sam is added here at $800 a month with no free trial. Staff change the price, and switch
a trial on or off, in the admin portal.
"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager

import sqlalchemy as sa
from alembic import op

revision: str = "20261117_0013"
down_revision: str | None = "20261117_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Name `public`: see 20261113_0003 for why an unqualified name is unsafe here.
_SCHEMA = "public"

_SAM_PLAN = "a2000000-0000-4000-8000-000000000001"


def upgrade() -> None:
    op.add_column(
        "billing_plans",
        sa.Column("kind", sa.Text(), nullable=False, server_default="organization"),
        schema=_SCHEMA,
    )
    op.create_check_constraint(
        "billing_plans_kind",
        "billing_plans",
        "kind IN ('organization', 'employee')",
        schema=_SCHEMA,
    )

    op.add_column(
        "tenant_subscriptions",
        sa.Column("item", sa.Text(), nullable=False, server_default=""),
        schema=_SCHEMA,
    )
    op.drop_constraint(
        "tenant_subscriptions_pkey", "tenant_subscriptions", type_="primary", schema=_SCHEMA
    )
    op.create_primary_key(
        "tenant_subscriptions_pkey", "tenant_subscriptions", ["tenant_id", "item"], schema=_SCHEMA
    )

    op.add_column(
        "billing_invoices",
        sa.Column("item", sa.Text(), nullable=False, server_default=""),
        schema=_SCHEMA,
    )
    op.drop_constraint(
        "billing_invoices_period_unique", "billing_invoices", type_="unique", schema=_SCHEMA
    )
    op.create_unique_constraint(
        "billing_invoices_period_unique",
        "billing_invoices",
        ["tenant_id", "item", "period_start"],
        schema=_SCHEMA,
    )

    # Row-level security is forced on this table and has no insert policy, so even the
    # owner cannot add a row. Lift the force for the one insert, inside this transaction.
    with _unforced("billing_plans"):
        op.execute(
            sa.text(
                "INSERT INTO public.billing_plans (id, key, name, description,"
                " monthly_price_cents, trial_days, sort, kind, updated_at)"
                " VALUES (CAST(:id AS uuid), 'outbound_sales', 'Sam (Outbound Sales)',"
                " 'Outbound Sales AI employee, per month.', 80000, 0, 100, 'employee', now())"
            ).bindparams(id=_SAM_PLAN)
        )


@contextmanager
def _unforced(*tables: str) -> Iterator[None]:
    for table in tables:
        op.execute(sa.text(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY"))
    yield
    for table in tables:
        op.execute(sa.text(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY"))


def downgrade() -> None:
    # AI employee subscriptions and invoices cannot exist without `item`.
    with _unforced("billing_invoices", "tenant_subscriptions", "billing_plans"):
        op.execute(sa.text("DELETE FROM public.billing_invoices WHERE item <> ''"))
        op.execute(sa.text("DELETE FROM public.tenant_subscriptions WHERE item <> ''"))
        op.execute(sa.text("DELETE FROM public.billing_plans WHERE kind = 'employee'"))

    op.drop_constraint(
        "billing_invoices_period_unique", "billing_invoices", type_="unique", schema=_SCHEMA
    )
    op.create_unique_constraint(
        "billing_invoices_period_unique",
        "billing_invoices",
        ["tenant_id", "period_start"],
        schema=_SCHEMA,
    )
    op.drop_column("billing_invoices", "item", schema=_SCHEMA)

    op.drop_constraint(
        "tenant_subscriptions_pkey", "tenant_subscriptions", type_="primary", schema=_SCHEMA
    )
    op.create_primary_key(
        "tenant_subscriptions_pkey", "tenant_subscriptions", ["tenant_id"], schema=_SCHEMA
    )
    op.drop_column("tenant_subscriptions", "item", schema=_SCHEMA)

    op.drop_constraint("billing_plans_kind", "billing_plans", type_="check", schema=_SCHEMA)
    op.drop_column("billing_plans", "kind", schema=_SCHEMA)
