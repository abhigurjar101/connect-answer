"""Client accounts: users, password hashes, sessions, and sign-in events."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261116_0005"
down_revision: str | None = "20261116_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Name `public`: see 20261113_0003 for why an unqualified name is unsafe here.
_SCHEMA = "public"

_MEMBERSHIPS_SELECT_BEFORE = """
CREATE POLICY tenant_memberships_select ON public.tenant_memberships
FOR SELECT
USING (
  current_setting('app.principal_kind', true) = 'staff'
  OR tenant_id::text = ANY (
    string_to_array(coalesce(current_setting('app.tenant_ids', true), ''), ',')
  )
)
"""

# A signed-in person may read their own memberships. Sign-in needs this to learn which
# tenants the person belongs to, before `app.tenant_ids` can be filled in.
_MEMBERSHIPS_SELECT_AFTER = """
CREATE POLICY tenant_memberships_select ON public.tenant_memberships
FOR SELECT
USING (
  current_setting('app.principal_kind', true) = 'staff'
  OR tenant_id::text = ANY (
    string_to_array(coalesce(current_setting('app.tenant_ids', true), ''), ',')
  )
  OR user_id::text = current_setting('app.user_id', true)
)
"""

_GRANTS = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'connect_app') THEN
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
      public.users, public.user_credentials, public.user_sessions, public.auth_events
      TO connect_app;
  END IF;
END
$$
"""


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("full_name", sa.Text(), nullable=False),
        sa.Column("phone", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.Text(), nullable=False, server_default="active"),
        sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("email", name="users_email_unique"),
        sa.CheckConstraint("email = lower(email)", name="users_email_lowercase"),
        sa.CheckConstraint("status IN ('active', 'disabled')", name="users_status"),
        schema=_SCHEMA,
    )
    op.create_table(
        "user_credentials",
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("public.users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        schema=_SCHEMA,
    )
    op.create_table(
        "user_sessions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("public.users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=False, server_default=""),
        sa.Column("client_hash", sa.Text(), nullable=False, server_default=""),
        sa.UniqueConstraint("token_hash", name="user_sessions_token_unique"),
        schema=_SCHEMA,
    )
    op.create_index("user_sessions_user_idx", "user_sessions", ["user_id"], schema=_SCHEMA)
    op.create_index("user_sessions_expires_idx", "user_sessions", ["expires_at"], schema=_SCHEMA)
    op.create_table(
        "auth_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("subject_hash", sa.Text(), nullable=False, server_default=""),
        sa.Column("client_hash", sa.Text(), nullable=False, server_default=""),
        schema=_SCHEMA,
    )
    op.create_index(
        "auth_events_subject_idx",
        "auth_events",
        ["event_type", "subject_hash", "occurred_at"],
        schema=_SCHEMA,
    )
    op.create_index(
        "auth_events_client_idx",
        "auth_events",
        ["event_type", "client_hash", "occurred_at"],
        schema=_SCHEMA,
    )
    op.create_index("auth_events_user_idx", "auth_events", ["user_id"], schema=_SCHEMA)
    # Account data, not tenant data: no tenant id and no row-level security. Only the
    # identity module reads these tables.
    op.execute(sa.text(_GRANTS))
    op.execute(sa.text("DROP POLICY tenant_memberships_select ON public.tenant_memberships"))
    op.execute(sa.text(_MEMBERSHIPS_SELECT_AFTER))


def downgrade() -> None:
    op.execute(sa.text("DROP POLICY tenant_memberships_select ON public.tenant_memberships"))
    op.execute(sa.text(_MEMBERSHIPS_SELECT_BEFORE))
    op.drop_index("auth_events_user_idx", table_name="auth_events", schema=_SCHEMA)
    op.drop_index("auth_events_client_idx", table_name="auth_events", schema=_SCHEMA)
    op.drop_index("auth_events_subject_idx", table_name="auth_events", schema=_SCHEMA)
    op.drop_table("auth_events", schema=_SCHEMA)
    op.drop_index("user_sessions_expires_idx", table_name="user_sessions", schema=_SCHEMA)
    op.drop_index("user_sessions_user_idx", table_name="user_sessions", schema=_SCHEMA)
    op.drop_table("user_sessions", schema=_SCHEMA)
    op.drop_table("user_credentials", schema=_SCHEMA)
    op.drop_table("users", schema=_SCHEMA)
