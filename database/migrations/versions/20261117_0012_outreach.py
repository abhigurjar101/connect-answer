"""Outreach: Sam's settings, leads, and the email, one set per tenant.

A tenant's own people read and write these rows while that tenant is the one they are
working in. Staff can read and write them too. Nobody else can see them.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261117_0012"
down_revision: str | None = "20261116_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Name `public`: see 20261113_0003 for why an unqualified name is unsafe here.
_SCHEMA = "public"
_TABLES = ("sales_agents", "sales_leads", "sales_email_templates")

_STAFF = "current_setting('app.principal_kind', true) = 'staff'"
_IN_MY_TENANTS = (
    "tenant_id::text = ANY ("
    "string_to_array(coalesce(current_setting('app.tenant_ids', true), ''), ','))"
)
_IS_ACTIVE_TENANT = (
    "current_setting('app.tenant_id', true) <> '' "
    "AND tenant_id::text = current_setting('app.tenant_id', true)"
)
_MINE = f"({_STAFF} OR ({_IS_ACTIVE_TENANT} AND {_IN_MY_TENANTS}))"


def _policies(table: str) -> list[str]:
    return [
        f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY",
        f"""
        CREATE POLICY {table}_tenant ON public.{table}
        FOR ALL USING {_MINE} WITH CHECK {_MINE}
        """,
    ]


_GRANTS = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'connect_app') THEN
    GRANT SELECT, INSERT, UPDATE ON TABLE public.sales_agents TO connect_app;
    GRANT SELECT, INSERT, UPDATE ON TABLE public.sales_leads TO connect_app;
    GRANT SELECT, INSERT, UPDATE ON TABLE public.sales_email_templates TO connect_app;
  END IF;
END
$$
"""


def _tenant(*, primary_key: bool) -> sa.Column[sa.Uuid]:
    return sa.Column(
        "tenant_id",
        sa.Uuid(),
        sa.ForeignKey("public.tenants.id", ondelete="CASCADE"),
        primary_key=primary_key,
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "sales_agents",
        _tenant(primary_key=True),
        sa.Column("hired_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("hired_by", sa.Uuid(), nullable=False),
        sa.Column("agent_name", sa.Text(), nullable=False),
        sa.Column("business_name", sa.Text(), nullable=False, server_default=""),
        sa.Column("from_name", sa.Text(), nullable=False, server_default=""),
        sa.Column("reply_to", sa.Text(), nullable=False, server_default=""),
        sa.Column("mailing_address", sa.Text(), nullable=False, server_default=""),
        sa.Column("time_zone", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("test_mode", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("test_address", sa.Text(), nullable=False, server_default=""),
        sa.Column("follow_up_gap_days", sa.Integer(), nullable=False),
        sa.Column("max_touches", sa.Integer(), nullable=False),
        sa.Column("daily_cap", sa.Integer(), nullable=False),
        sa.Column("window_start", sa.Text(), nullable=False),
        sa.Column("window_end", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("mode IN ('manual', 'automatic')", name="sales_agents_mode"),
        sa.CheckConstraint("daily_cap BETWEEN 1 AND 200", name="sales_agents_daily_cap"),
        sa.CheckConstraint("max_touches BETWEEN 1 AND 10", name="sales_agents_max_touches"),
        sa.CheckConstraint("follow_up_gap_days BETWEEN 1 AND 30", name="sales_agents_gap"),
        schema=_SCHEMA,
    )
    op.create_table(
        "sales_leads",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(primary_key=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("first_name", sa.Text(), nullable=False, server_default=""),
        sa.Column("last_name", sa.Text(), nullable=False, server_default=""),
        sa.Column("company", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        # One row per address and tenant, so a stopped lead cannot be added again.
        sa.UniqueConstraint("tenant_id", "email", name="sales_leads_email_unique"),
        sa.CheckConstraint("email = lower(email)", name="sales_leads_email_lower"),
        sa.CheckConstraint(
            "status IN ('active', 'do_not_contact', 'unsubscribed', 'bounced')",
            name="sales_leads_status",
        ),
        sa.CheckConstraint("source IN ('manual', 'import')", name="sales_leads_source"),
        schema=_SCHEMA,
    )
    op.create_index(
        "sales_leads_list_idx", "sales_leads", ["tenant_id", "status", "created_at"], schema=_SCHEMA
    )
    op.create_table(
        "sales_email_templates",
        _tenant(primary_key=True),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=False),
        schema=_SCHEMA,
    )
    op.execute(sa.text(_GRANTS))
    for table in _TABLES:
        for statement in _policies(table):
            op.execute(sa.text(statement))


def downgrade() -> None:
    op.drop_table("sales_email_templates", schema=_SCHEMA)
    op.drop_index("sales_leads_list_idx", table_name="sales_leads", schema=_SCHEMA)
    op.drop_table("sales_leads", schema=_SCHEMA)
    op.drop_table("sales_agents", schema=_SCHEMA)
