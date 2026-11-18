"""Billing: plans, one subscription and one card on file per tenant, and invoices.

The three plans added here are placeholders. Staff set the real names and prices in the
admin portal.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261116_0011"
down_revision: str | None = "20261116_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Name `public`: see 20261113_0003 for why an unqualified name is unsafe here.
_SCHEMA = "public"

_STAFF = "current_setting('app.principal_kind', true) = 'staff'"
_SIGNED_IN = "current_setting('app.principal_kind', true) IN ('staff', 'client')"
_IN_MY_TENANTS = (
    "tenant_id::text = ANY ("
    "string_to_array(coalesce(current_setting('app.tenant_ids', true), ''), ','))"
)
_IS_ACTIVE_TENANT = (
    "current_setting('app.tenant_id', true) <> '' "
    "AND tenant_id::text = current_setting('app.tenant_id', true)"
)


def _staff_writes(table: str) -> list[str]:
    """The tenant's people read their own rows. Only staff and the scheduler write."""
    return [
        f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY",
        f"""
        CREATE POLICY {table}_select ON public.{table}
        FOR SELECT USING ({_STAFF} OR {_IN_MY_TENANTS})
        """,
        f"""
        CREATE POLICY {table}_insert ON public.{table}
        FOR INSERT WITH CHECK ({_STAFF})
        """,
        f"""
        CREATE POLICY {table}_update ON public.{table}
        FOR UPDATE USING ({_STAFF}) WITH CHECK ({_STAFF})
        """,
    ]


_STATEMENTS = (
    "ALTER TABLE public.billing_plans ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.billing_plans FORCE ROW LEVEL SECURITY",
    f"CREATE POLICY billing_plans_select ON public.billing_plans FOR SELECT USING ({_SIGNED_IN})",
    f"""
    CREATE POLICY billing_plans_update ON public.billing_plans
    FOR UPDATE USING ({_STAFF}) WITH CHECK ({_STAFF})
    """,
    *_staff_writes("tenant_subscriptions"),
    *_staff_writes("billing_invoices"),
    # The card on file is the one billing row a tenant's own administrator changes.
    "ALTER TABLE public.tenant_payment_methods ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.tenant_payment_methods FORCE ROW LEVEL SECURITY",
    f"""
    CREATE POLICY tenant_payment_methods_select ON public.tenant_payment_methods
    FOR SELECT USING ({_STAFF} OR {_IN_MY_TENANTS})
    """,
    f"""
    CREATE POLICY tenant_payment_methods_modify ON public.tenant_payment_methods
    FOR ALL
    USING ({_STAFF} OR ({_IS_ACTIVE_TENANT} AND {_IN_MY_TENANTS}))
    WITH CHECK ({_STAFF} OR ({_IS_ACTIVE_TENANT} AND {_IN_MY_TENANTS}))
    """,
)

_GRANTS = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'connect_app') THEN
    GRANT SELECT, UPDATE ON TABLE public.billing_plans TO connect_app;
    GRANT SELECT, INSERT, UPDATE ON TABLE public.tenant_subscriptions TO connect_app;
    GRANT SELECT, INSERT, UPDATE ON TABLE public.billing_invoices TO connect_app;
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.tenant_payment_methods TO connect_app;
  END IF;
END
$$
"""

_PLACEHOLDER_PLANS = (
    ("a1000000-0000-4000-8000-000000000001", "starter", "Starter", 29900, 10),
    ("a1000000-0000-4000-8000-000000000002", "business", "Business", 79900, 20),
    ("a1000000-0000-4000-8000-000000000003", "enterprise", "Enterprise", 199900, 30),
)


def upgrade() -> None:
    op.create_table(
        "billing_plans",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("monthly_price_cents", sa.Integer(), nullable=False),
        sa.Column("trial_days", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("sort", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("key", name="billing_plans_key_unique"),
        sa.CheckConstraint("monthly_price_cents >= 0", name="billing_plans_price"),
        sa.CheckConstraint("trial_days >= 0", name="billing_plans_trial"),
        schema=_SCHEMA,
    )
    op.create_table(
        "tenant_subscriptions",
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("public.tenants.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("plan_id", sa.Uuid(), sa.ForeignKey("public.billing_plans.id"), nullable=False),
        sa.Column("plan_name", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("monthly_price_cents", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("trial_ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_charge_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("canceled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('trialing', 'active', 'past_due', 'canceled')",
            name="tenant_subscriptions_status",
        ),
        schema=_SCHEMA,
    )
    op.create_index(
        "tenant_subscriptions_due_idx",
        "tenant_subscriptions",
        ["status", "next_charge_at"],
        schema=_SCHEMA,
    )
    op.create_table(
        "tenant_payment_methods",
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("public.tenants.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("provider_customer_id", sa.Text(), nullable=False),
        sa.Column("provider_payment_method_id", sa.Text(), nullable=False),
        sa.Column("brand", sa.Text(), nullable=False, server_default=""),
        sa.Column("last4", sa.Text(), nullable=False, server_default=""),
        sa.Column("expires", sa.Text(), nullable=False, server_default=""),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=False),
        # Four digits to show the customer. Never a card number.
        sa.CheckConstraint("char_length(last4) <= 4", name="tenant_payment_methods_last4"),
        schema=_SCHEMA,
    )
    op.create_table(
        "billing_invoices",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("public.tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("plan_name", sa.Text(), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("provider_transaction_id", sa.Text(), nullable=False, server_default=""),
        sa.Column("failure", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        # One invoice per tenant and period, so a period cannot be billed twice.
        sa.UniqueConstraint("tenant_id", "period_start", name="billing_invoices_period_unique"),
        sa.CheckConstraint(
            "status IN ('charging', 'paid', 'failed', 'uncertain', 'void')",
            name="billing_invoices_status",
        ),
        sa.CheckConstraint("amount_cents >= 0", name="billing_invoices_amount"),
        schema=_SCHEMA,
    )
    op.create_index("billing_invoices_status_idx", "billing_invoices", ["status"], schema=_SCHEMA)
    for plan_id, key, name, price, sort in _PLACEHOLDER_PLANS:
        op.execute(
            sa.text(
                "INSERT INTO public.billing_plans (id, key, name, description,"
                " monthly_price_cents, trial_days, sort, updated_at)"
                " VALUES (CAST(:id AS uuid), :key, :name,"
                " 'Placeholder. Set the real name and price.', :price, 14, :sort, now())"
            ).bindparams(id=plan_id, key=key, name=name, price=price, sort=sort)
        )
    op.execute(sa.text(_GRANTS))
    for statement in _STATEMENTS:
        op.execute(sa.text(statement))


def downgrade() -> None:
    op.drop_index("billing_invoices_status_idx", table_name="billing_invoices", schema=_SCHEMA)
    op.drop_table("billing_invoices", schema=_SCHEMA)
    op.drop_table("tenant_payment_methods", schema=_SCHEMA)
    op.drop_index("tenant_subscriptions_due_idx", table_name="tenant_subscriptions", schema=_SCHEMA)
    op.drop_table("tenant_subscriptions", schema=_SCHEMA)
    op.drop_table("billing_plans", schema=_SCHEMA)
