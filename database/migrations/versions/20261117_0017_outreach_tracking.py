"""Outreach: opens and clicks, and the summary email.

`sales_events` records an open or a click on one real email. It stores no address and no
device details, only whether the visit looks automatic. `sales_agents` gets the switch for
tracking and the choice of summary email.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261117_0017"
down_revision: str | None = "20261117_0016"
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
    GRANT SELECT, INSERT ON TABLE public.sales_events TO connect_app;
  END IF;
END
$$
"""


def upgrade() -> None:
    op.add_column(
        "sales_agents",
        sa.Column("track_opens", sa.Boolean(), nullable=False, server_default=sa.true()),
        schema=_SCHEMA,
    )
    op.add_column(
        "sales_agents",
        sa.Column("summary", sa.Text(), nullable=False, server_default="off"),
        schema=_SCHEMA,
    )
    op.add_column(
        "sales_agents",
        sa.Column("summary_sent_on", sa.Date(), nullable=True),
        schema=_SCHEMA,
    )
    op.create_check_constraint(
        "sales_agents_summary",
        "sales_agents",
        "summary IN ('off', 'daily', 'weekly')",
        schema=_SCHEMA,
    )
    op.create_table(
        "sales_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("public.tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "send_id",
            sa.Uuid(),
            sa.ForeignKey("public.sales_sends.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "lead_id",
            sa.Uuid(),
            sa.ForeignKey("public.sales_leads.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False, server_default=""),
        # True when the visit looks like a mail scanner or a bot, not a person.
        sa.Column("likely_scanner", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('open', 'click')", name="sales_events_kind"),
        schema=_SCHEMA,
    )
    op.create_index(
        "sales_events_lead_idx", "sales_events", ["tenant_id", "lead_id", "kind"], schema=_SCHEMA
    )
    op.create_index(
        "sales_events_recent_idx", "sales_events", ["tenant_id", "created_at"], schema=_SCHEMA
    )
    op.execute(sa.text(_GRANTS))
    op.execute(sa.text("ALTER TABLE public.sales_events ENABLE ROW LEVEL SECURITY"))
    op.execute(sa.text("ALTER TABLE public.sales_events FORCE ROW LEVEL SECURITY"))
    op.execute(
        sa.text(
            "CREATE POLICY sales_events_tenant ON public.sales_events "
            f"FOR ALL USING {_MINE} WITH CHECK {_MINE}"
        )
    )


def downgrade() -> None:
    op.drop_table("sales_events", schema=_SCHEMA)
    op.drop_constraint("sales_agents_summary", "sales_agents", schema=_SCHEMA)
    op.drop_column("sales_agents", "summary_sent_on", schema=_SCHEMA)
    op.drop_column("sales_agents", "summary", schema=_SCHEMA)
    op.drop_column("sales_agents", "track_opens", schema=_SCHEMA)
