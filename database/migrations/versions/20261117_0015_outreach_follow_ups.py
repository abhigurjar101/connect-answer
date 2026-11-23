"""Outreach: follow-up emails, and a switch that lets Sam send by itself.

`sales_agents.running` is the Start and Pause button. `sales_follow_ups` holds the
second, third and later emails of the sequence. The first email stays in
`sales_email_templates`.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261117_0015"
down_revision: str | None = "20261117_0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA = "public"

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

_GRANTS = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'connect_app') THEN
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.sales_follow_ups TO connect_app;
  END IF;
END
$$
"""


def upgrade() -> None:
    op.add_column(
        "sales_agents",
        sa.Column("running", sa.Boolean(), nullable=False, server_default=sa.false()),
        schema=_SCHEMA,
    )
    op.create_table(
        "sales_follow_ups",
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("public.tenants.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("touch", sa.Integer(), primary_key=True),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("touch >= 2 AND touch <= 10", name="sales_follow_ups_touch"),
        schema=_SCHEMA,
    )
    # `skipped`: left out because a detail the email needs was blank.
    op.drop_constraint("sales_sends_status", "sales_sends", schema=_SCHEMA)
    op.create_check_constraint(
        "sales_sends_status",
        "sales_sends",
        "status IN ('sending', 'sent', 'failed', 'skipped')",
        schema=_SCHEMA,
    )
    op.execute(sa.text(_GRANTS))
    op.execute(sa.text("ALTER TABLE public.sales_follow_ups ENABLE ROW LEVEL SECURITY"))
    op.execute(sa.text("ALTER TABLE public.sales_follow_ups FORCE ROW LEVEL SECURITY"))
    op.execute(
        sa.text(
            f"CREATE POLICY sales_follow_ups_tenant ON public.sales_follow_ups "
            f"FOR ALL USING {_MINE} WITH CHECK {_MINE}"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM public.sales_sends WHERE status = 'skipped'"))
    op.drop_constraint("sales_sends_status", "sales_sends", schema=_SCHEMA)
    op.create_check_constraint(
        "sales_sends_status",
        "sales_sends",
        "status IN ('sending', 'sent', 'failed')",
        schema=_SCHEMA,
    )
    op.drop_table("sales_follow_ups", schema=_SCHEMA)
    op.drop_column("sales_agents", "running", schema=_SCHEMA)
