"""Leads from the website: contact form, chat, booked calls, and AI voice calls."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261113_0003"
down_revision: str | None = "20261113_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Name `public`: the owner role is called `connect` and a `connect` schema exists, so an
# unqualified name would land in that schema, where the application role does not look.
_SCHEMA = "public"
_TABLE = "concierge_leads"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="new"),
        sa.Column("name", sa.Text(), nullable=False, server_default=""),
        sa.Column("email", sa.Text(), nullable=False, server_default=""),
        sa.Column("phone", sa.Text(), nullable=False, server_default=""),
        sa.Column("company", sa.Text(), nullable=False, server_default=""),
        sa.Column("interest", sa.Text(), nullable=False, server_default=""),
        sa.Column("message", sa.Text(), nullable=False, server_default=""),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "source IN ('contact_form', 'chat', 'call_booking', 'voice_call')",
            name="concierge_leads_source",
        ),
        sa.CheckConstraint(
            "status IN ('new', 'contacted', 'qualified', 'closed')",
            name="concierge_leads_status",
        ),
        schema=_SCHEMA,
    )
    op.create_index("concierge_leads_created_idx", _TABLE, ["created_at"], schema=_SCHEMA)
    op.create_index("concierge_leads_status_idx", _TABLE, ["status", "created_at"], schema=_SCHEMA)
    op.create_index("concierge_leads_email_idx", _TABLE, ["email"], schema=_SCHEMA)
    # Website data, not tenant data: no tenant id and no row-level security.
    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
              IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'connect_app') THEN
                GRANT SELECT, INSERT, UPDATE ON TABLE public.concierge_leads TO connect_app;
              END IF;
            END
            $$
            """
        )
    )


def downgrade() -> None:
    op.drop_index("concierge_leads_email_idx", table_name=_TABLE, schema=_SCHEMA)
    op.drop_index("concierge_leads_status_idx", table_name=_TABLE, schema=_SCHEMA)
    op.drop_index("concierge_leads_created_idx", table_name=_TABLE, schema=_SCHEMA)
    op.drop_table(_TABLE, schema=_SCHEMA)
