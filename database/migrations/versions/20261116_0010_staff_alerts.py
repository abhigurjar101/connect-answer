"""Staff alerts, and when a tenant asked to go live."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261116_0010"
down_revision: str | None = "20261116_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Name `public`: see 20261113_0003 for why an unqualified name is unsafe here.
_SCHEMA = "public"

_STAFF = "current_setting('app.principal_kind', true) = 'staff'"

_STATEMENTS = (
    "ALTER TABLE public.staff_alerts ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.staff_alerts FORCE ROW LEVEL SECURITY",
    f"""
    CREATE POLICY staff_alerts_staff ON public.staff_alerts
    FOR ALL USING ({_STAFF}) WITH CHECK ({_STAFF})
    """,
)

_GRANTS = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'connect_app') THEN
    GRANT SELECT, INSERT, UPDATE ON TABLE public.staff_alerts TO connect_app;
  END IF;
END
$$
"""


def upgrade() -> None:
    op.add_column(
        "tenants",
        sa.Column("go_live_requested_at", sa.DateTime(timezone=True), nullable=True),
        schema=_SCHEMA,
    )
    op.create_table(
        "staff_alerts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("rule", sa.Text(), nullable=False),
        sa.Column("subject_key", sa.Text(), nullable=False),
        sa.Column("severity", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False, server_default=""),
        # No foreign key: the alert outlives the tenant it describes.
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_by", sa.Uuid(), nullable=True),
        sa.Column("acknowledged_email", sa.Text(), nullable=False, server_default=""),
        sa.CheckConstraint(
            "severity IN ('critical', 'warning', 'info')", name="staff_alerts_severity"
        ),
        schema=_SCHEMA,
    )
    # One open alert per thing that is wrong.
    op.create_index(
        "staff_alerts_open_unique",
        "staff_alerts",
        ["rule", "subject_key"],
        unique=True,
        schema=_SCHEMA,
        postgresql_where=sa.text("resolved_at IS NULL"),
    )
    op.create_index("staff_alerts_seen_idx", "staff_alerts", ["last_seen_at"], schema=_SCHEMA)
    op.execute(sa.text(_GRANTS))
    for statement in _STATEMENTS:
        op.execute(sa.text(statement))


def downgrade() -> None:
    op.drop_index("staff_alerts_seen_idx", table_name="staff_alerts", schema=_SCHEMA)
    op.drop_index("staff_alerts_open_unique", table_name="staff_alerts", schema=_SCHEMA)
    op.drop_table("staff_alerts", schema=_SCHEMA)
    op.drop_column("tenants", "go_live_requested_at", schema=_SCHEMA)
