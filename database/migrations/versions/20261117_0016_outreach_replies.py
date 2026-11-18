"""Outreach: replies to Sam's emails, and the leads Sam hands to the team.

A reply row keeps only the sender, the subject and Google's short preview of the text,
never the full message. `sales_sends.thread_id` is how a reply is matched to the email it
answers. `sales_handoffs` is the Hot leads list.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261117_0016"
down_revision: str | None = "20261117_0015"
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
    GRANT SELECT, INSERT ON TABLE public.sales_replies TO connect_app;
    GRANT SELECT, INSERT, UPDATE ON TABLE public.sales_handoffs TO connect_app;
  END IF;
END
$$
"""

_REPLY_KINDS = (
    "'interested', 'call_request', 'question', 'not_now', 'not_interested', 'wrong_person', "
    "'opt_out', 'complaint', 'out_of_office', 'auto_reply', 'bounce', 'other'"
)
_HANDOFF_STATUSES = "'new', 'accepted', 'scheduled', 'won', 'lost', 'returned'"


def _policy(table: str) -> list[str]:
    return [
        f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY {table}_tenant ON public.{table} FOR ALL USING {_MINE} WITH CHECK {_MINE}",
    ]


def upgrade() -> None:
    op.drop_constraint("sales_leads_status", "sales_leads", schema=_SCHEMA)
    op.create_check_constraint(
        "sales_leads_status",
        "sales_leads",
        "status IN ('active', 'do_not_contact', 'unsubscribed', 'bounced', 'replied')",
        schema=_SCHEMA,
    )
    op.add_column(
        "sales_sends",
        sa.Column("thread_id", sa.Text(), nullable=False, server_default=""),
        schema=_SCHEMA,
    )
    op.create_index(
        "sales_sends_thread_idx", "sales_sends", ["tenant_id", "thread_id"], schema=_SCHEMA
    )
    op.add_column(
        "sales_mailboxes",
        sa.Column("can_read", sa.Boolean(), nullable=False, server_default=sa.false()),
        schema=_SCHEMA,
    )
    op.add_column(
        "sales_mailboxes",
        sa.Column("replies_checked_at", sa.DateTime(timezone=True), nullable=True),
        schema=_SCHEMA,
    )

    op.create_table(
        "sales_replies",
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
            sa.ForeignKey("public.sales_leads.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("thread_id", sa.Text(), nullable=False, server_default=""),
        sa.Column("message_id", sa.Text(), nullable=False, server_default=""),
        sa.Column("from_address", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("snippet", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(f"kind IN ({_REPLY_KINDS})", name="sales_replies_kind"),
        schema=_SCHEMA,
    )
    # One row per message from the provider, so checking twice never counts a reply twice.
    op.create_index(
        "sales_replies_message_once",
        "sales_replies",
        ["tenant_id", "message_id"],
        unique=True,
        schema=_SCHEMA,
        postgresql_where=sa.text("message_id <> ''"),
    )
    op.create_index(
        "sales_replies_recent_idx", "sales_replies", ["tenant_id", "received_at"], schema=_SCHEMA
    )

    op.create_table(
        "sales_handoffs",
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
            sa.ForeignKey("public.sales_leads.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "reply_id",
            sa.Uuid(),
            sa.ForeignKey("public.sales_replies.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("meeting_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(f"status IN ({_HANDOFF_STATUSES})", name="sales_handoffs_status"),
        schema=_SCHEMA,
    )
    op.create_index(
        "sales_handoffs_recent_idx", "sales_handoffs", ["tenant_id", "created_at"], schema=_SCHEMA
    )
    op.execute(sa.text(_GRANTS))
    for table in ("sales_replies", "sales_handoffs"):
        for statement in _policy(table):
            op.execute(sa.text(statement))


def downgrade() -> None:
    op.drop_table("sales_handoffs", schema=_SCHEMA)
    op.drop_table("sales_replies", schema=_SCHEMA)
    op.drop_column("sales_mailboxes", "replies_checked_at", schema=_SCHEMA)
    op.drop_column("sales_mailboxes", "can_read", schema=_SCHEMA)
    op.drop_index("sales_sends_thread_idx", table_name="sales_sends", schema=_SCHEMA)
    op.drop_column("sales_sends", "thread_id", schema=_SCHEMA)
    op.execute(sa.text("UPDATE public.sales_leads SET status = 'active' WHERE status = 'replied'"))
    op.drop_constraint("sales_leads_status", "sales_leads", schema=_SCHEMA)
    op.create_check_constraint(
        "sales_leads_status",
        "sales_leads",
        "status IN ('active', 'do_not_contact', 'unsubscribed', 'bounced')",
        schema=_SCHEMA,
    )
