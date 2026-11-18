"""Outreach: the Google mailbox Sam sends from, and a record of every email sent.

A customer's Google client secret and refresh token are kept here, encrypted by the
application before they are written. The database never sees them in the clear.

`sales_sends` has a rule of its own: a lead can have only one real first email that is
not `failed`. That is what stops a second copy if a run is started twice at once or
stops half way.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261117_0014"
down_revision: str | None = "20261117_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Name `public`: see 20261113_0003 for why an unqualified name is unsafe here.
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
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.sales_mailboxes TO connect_app;
    GRANT SELECT, INSERT, UPDATE ON TABLE public.sales_sends TO connect_app;
  END IF;
END
$$
"""


def _policies(table: str) -> list[str]:
    return [
        f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY",
        f"""
        CREATE POLICY {table}_tenant ON public.{table}
        FOR ALL USING {_MINE} WITH CHECK {_MINE}
        """,
    ]


def upgrade() -> None:
    op.create_table(
        "sales_mailboxes",
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("public.tenants.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("client_id", sa.Text(), nullable=False),
        sa.Column("client_secret_sealed", sa.Text(), nullable=False),
        sa.Column("refresh_token_sealed", sa.Text(), nullable=False, server_default=""),
        sa.Column("address", sa.Text(), nullable=False, server_default=""),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("pending_hash", sa.Text(), nullable=False, server_default=""),
        sa.Column("pending_expires", sa.DateTime(timezone=True), nullable=True),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('app_saved', 'connected', 'needs_reconnect')",
            name="sales_mailboxes_state",
        ),
        schema=_SCHEMA,
    )
    op.create_table(
        "sales_sends",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("public.tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "lead_id",
            sa.Uuid(),
            sa.ForeignKey("public.sales_leads.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("touch", sa.Integer(), nullable=False),
        sa.Column("to_address", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("is_test", sa.Boolean(), nullable=False),
        sa.Column("provider_message_id", sa.Text(), nullable=False, server_default=""),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('sending', 'sent', 'failed')", name="sales_sends_status"),
        sa.CheckConstraint("touch >= 1", name="sales_sends_touch"),
        schema=_SCHEMA,
    )
    op.create_index(
        "sales_sends_once",
        "sales_sends",
        ["tenant_id", "lead_id", "touch"],
        unique=True,
        schema=_SCHEMA,
        postgresql_where=sa.text("is_test = false AND status <> 'failed' AND lead_id IS NOT NULL"),
    )
    op.create_index(
        "sales_sends_recent_idx", "sales_sends", ["tenant_id", "created_at"], schema=_SCHEMA
    )
    op.execute(sa.text(_GRANTS))
    for table in ("sales_mailboxes", "sales_sends"):
        for statement in _policies(table):
            op.execute(sa.text(statement))


def downgrade() -> None:
    op.drop_index("sales_sends_recent_idx", table_name="sales_sends", schema=_SCHEMA)
    op.drop_index("sales_sends_once", table_name="sales_sends", schema=_SCHEMA)
    op.drop_table("sales_sends", schema=_SCHEMA)
    op.drop_table("sales_mailboxes", schema=_SCHEMA)
