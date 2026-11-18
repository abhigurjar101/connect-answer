"""Staff portal: an append-only audit log, invitations from staff to register an
organization, and when a tenant was approved."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261116_0008"
down_revision: str | None = "20261116_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Name `public`: see 20261113_0003 for why an unqualified name is unsafe here.
_SCHEMA = "public"

_STAFF = "current_setting('app.principal_kind', true) = 'staff'"
_REGISTRATION = "current_setting('app.principal_kind', true) = 'registration'"
_THIS_INVITATION = (
    "current_setting('app.invitation_hash', true) <> '' "
    "AND token_hash = current_setting('app.invitation_hash', true)"
)

_STATEMENTS = (
    # The audit log can be read and added to by staff. There is no policy for update or
    # delete, and those privileges are revoked below, so a row cannot be changed or
    # removed through the application role.
    "ALTER TABLE public.staff_audit_log ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.staff_audit_log FORCE ROW LEVEL SECURITY",
    f"CREATE POLICY staff_audit_log_select ON public.staff_audit_log FOR SELECT USING ({_STAFF})",
    f"""
    CREATE POLICY staff_audit_log_insert ON public.staff_audit_log
    FOR INSERT WITH CHECK ({_STAFF})
    """,
    "ALTER TABLE public.organization_invitations ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.organization_invitations FORCE ROW LEVEL SECURITY",
    f"""
    CREATE POLICY organization_invitations_staff ON public.organization_invitations
    FOR ALL USING ({_STAFF}) WITH CHECK ({_STAFF})
    """,
    # The invited person is not signed in when they register. They may read and close
    # the one invitation whose token hash they hold.
    f"""
    CREATE POLICY organization_invitations_registration_select
    ON public.organization_invitations
    FOR SELECT USING ({_REGISTRATION} AND {_THIS_INVITATION})
    """,
    f"""
    CREATE POLICY organization_invitations_registration_accept
    ON public.organization_invitations
    FOR UPDATE
    USING ({_REGISTRATION} AND {_THIS_INVITATION} AND accepted_at IS NULL)
    WITH CHECK ({_REGISTRATION} AND {_THIS_INVITATION} AND accepted_at IS NOT NULL)
    """,
)

_GRANTS = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'connect_app') THEN
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.organization_invitations
      TO connect_app;
    REVOKE ALL ON TABLE public.staff_audit_log FROM connect_app;
    GRANT SELECT, INSERT ON TABLE public.staff_audit_log TO connect_app;
  END IF;
END
$$
"""


def upgrade() -> None:
    op.add_column(
        "tenants",
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        schema=_SCHEMA,
    )
    op.create_table(
        "staff_audit_log",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("actor_email", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        # No foreign key: the entry outlives the tenant it describes.
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("subject", sa.Text(), nullable=False, server_default=""),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("details", postgresql.JSONB(), nullable=False, server_default="{}"),
        schema=_SCHEMA,
    )
    op.create_index("staff_audit_log_time_idx", "staff_audit_log", ["occurred_at"], schema=_SCHEMA)
    op.create_index(
        "staff_audit_log_tenant_idx",
        "staff_audit_log",
        ["tenant_id", "occurred_at"],
        schema=_SCHEMA,
    )
    op.create_table(
        "organization_invitations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("organization_name", sa.Text(), nullable=False),
        sa.Column("organization_type", sa.Text(), nullable=False),
        # Empty until the worker sends the email: the token is made at send time.
        sa.Column("token_hash", sa.Text(), nullable=True),
        sa.Column("invited_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("token_hash", name="organization_invitations_token_unique"),
        sa.CheckConstraint("email = lower(email)", name="organization_invitations_email_lowercase"),
        schema=_SCHEMA,
    )
    # One open invitation per address.
    op.create_index(
        "organization_invitations_open_unique",
        "organization_invitations",
        ["email"],
        unique=True,
        schema=_SCHEMA,
        postgresql_where=sa.text("accepted_at IS NULL AND revoked_at IS NULL"),
    )
    op.execute(sa.text(_GRANTS))
    for statement in _STATEMENTS:
        op.execute(sa.text(statement))


def downgrade() -> None:
    op.drop_index(
        "organization_invitations_open_unique",
        table_name="organization_invitations",
        schema=_SCHEMA,
    )
    op.drop_table("organization_invitations", schema=_SCHEMA)
    op.drop_index("staff_audit_log_tenant_idx", table_name="staff_audit_log", schema=_SCHEMA)
    op.drop_index("staff_audit_log_time_idx", table_name="staff_audit_log", schema=_SCHEMA)
    op.drop_table("staff_audit_log", schema=_SCHEMA)
    op.drop_column("tenants", "approved_at", schema=_SCHEMA)
