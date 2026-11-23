"""Onboarding: organization profile, branches, user invitations, skipped sections, and the
policies that let an invited person join and an administrator ask to go live."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261116_0007"
down_revision: str | None = "20261116_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Name `public`: see 20261113_0003 for why an unqualified name is unsafe here.
_SCHEMA = "public"
_TENANT_TABLES = (
    "tenant_profiles",
    "tenant_branches",
    "tenant_invitations",
    "tenant_onboarding_skips",
)

_STAFF = "current_setting('app.principal_kind', true) = 'staff'"
_IN_MY_TENANTS = (
    "tenant_id::text = ANY ("
    "string_to_array(coalesce(current_setting('app.tenant_ids', true), ''), ','))"
)
_IS_ACTIVE_TENANT = (
    "current_setting('app.tenant_id', true) <> '' "
    "AND tenant_id::text = current_setting('app.tenant_id', true)"
)
_REGISTRATION = "current_setting('app.principal_kind', true) = 'registration'"
_THIS_INVITATION = (
    "current_setting('app.invitation_hash', true) <> '' "
    "AND token_hash = current_setting('app.invitation_hash', true)"
)


def _tenant_policies(table: str) -> list[str]:
    """The standard pair: read in any of your tenants, write in the active one."""
    return [
        f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY",
        f"""
        CREATE POLICY {table}_select ON public.{table}
        FOR SELECT
        USING ({_STAFF} OR {_IN_MY_TENANTS})
        """,
        f"""
        CREATE POLICY {table}_modify ON public.{table}
        FOR ALL
        USING ({_STAFF} OR ({_IS_ACTIVE_TENANT} AND {_IN_MY_TENANTS}))
        WITH CHECK ({_STAFF} OR ({_IS_ACTIVE_TENANT} AND {_IN_MY_TENANTS}))
        """,
    ]


# An invited person is not signed in when they accept. The `registration` kind may read
# and close the one invitation whose token hash it holds, and may add the membership that
# invitation names: same tenant, same role, still open. Nothing else.
_EXTRA_POLICIES = {
    "tenant_invitations_registration_select": f"""
        CREATE POLICY tenant_invitations_registration_select ON public.tenant_invitations
        FOR SELECT
        USING ({_REGISTRATION} AND {_THIS_INVITATION})
    """,
    "tenant_invitations_registration_accept": f"""
        CREATE POLICY tenant_invitations_registration_accept ON public.tenant_invitations
        FOR UPDATE
        USING ({_REGISTRATION} AND {_THIS_INVITATION} AND accepted_at IS NULL)
        WITH CHECK ({_REGISTRATION} AND {_THIS_INVITATION} AND accepted_at IS NOT NULL)
    """,
    "tenant_memberships_invitation_insert": f"""
        CREATE POLICY tenant_memberships_invitation_insert ON public.tenant_memberships
        FOR INSERT
        WITH CHECK (
          {_REGISTRATION}
          AND user_id::text = current_setting('app.user_id', true)
          AND EXISTS (
            SELECT 1 FROM public.tenant_invitations i
            WHERE i.tenant_id = tenant_memberships.tenant_id
              AND i.role = tenant_memberships.role
              AND current_setting('app.invitation_hash', true) <> ''
              AND i.token_hash = current_setting('app.invitation_hash', true)
              AND i.accepted_at IS NULL
              AND i.revoked_at IS NULL
              AND i.expires_at > now()
          )
        )
    """,
    # A member of a tenant in onboarding may send it for approval. Which member may do so
    # (an administrator) is checked in the application.
    "tenants_client_go_live": """
        CREATE POLICY tenants_client_go_live ON public.tenants
        FOR UPDATE
        USING (
          current_setting('app.principal_kind', true) = 'client'
          AND lifecycle_status = 'onboarding'
          AND id::text = current_setting('app.tenant_id', true)
          AND id::text = ANY (
            string_to_array(coalesce(current_setting('app.tenant_ids', true), ''), ',')
          )
        )
        WITH CHECK (lifecycle_status = 'pending_approval')
    """,
}
_EXTRA_POLICY_TABLES = {
    "tenant_invitations_registration_select": "tenant_invitations",
    "tenant_invitations_registration_accept": "tenant_invitations",
    "tenant_memberships_invitation_insert": "tenant_memberships",
    "tenants_client_go_live": "tenants",
}

_GRANTS = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'connect_app') THEN
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
      public.tenant_profiles, public.tenant_branches, public.tenant_invitations,
      public.tenant_onboarding_skips
      TO connect_app;
  END IF;
END
$$
"""


def _tenant_fk() -> sa.ForeignKey:
    return sa.ForeignKey("public.tenants.id", ondelete="CASCADE")


def _address_columns() -> list[sa.Column[str]]:
    return [
        sa.Column(name, sa.Text(), nullable=False, server_default="")
        for name in ("address_line1", "address_line2", "city", "state", "postal_code")
    ]


def upgrade() -> None:
    op.create_table(
        "tenant_profiles",
        sa.Column("tenant_id", sa.Uuid(), _tenant_fk(), primary_key=True),
        sa.Column("legal_name", sa.Text(), nullable=False, server_default=""),
        sa.Column("tax_id", sa.Text(), nullable=False, server_default=""),
        sa.Column("npi", sa.Text(), nullable=False, server_default=""),
        *_address_columns(),
        sa.Column("go_live_date", sa.Date(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        schema=_SCHEMA,
    )
    op.create_table(
        "tenant_branches",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), _tenant_fk(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        *_address_columns(),
        sa.Column("phone", sa.Text(), nullable=False, server_default=""),
        sa.Column("npi", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        schema=_SCHEMA,
    )
    op.create_index("tenant_branches_tenant_idx", "tenant_branches", ["tenant_id"], schema=_SCHEMA)
    op.create_table(
        "tenant_invitations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), _tenant_fk(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        # Empty until the worker sends the email: the token is made at send time.
        sa.Column("token_hash", sa.Text(), nullable=True),
        sa.Column("invited_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("token_hash", name="tenant_invitations_token_unique"),
        sa.CheckConstraint("role IN ('admin', 'member')", name="tenant_invitations_role"),
        sa.CheckConstraint("email = lower(email)", name="tenant_invitations_email_lowercase"),
        schema=_SCHEMA,
    )
    op.create_index(
        "tenant_invitations_tenant_idx", "tenant_invitations", ["tenant_id"], schema=_SCHEMA
    )
    # One open invitation per address in a tenant.
    op.create_index(
        "tenant_invitations_open_unique",
        "tenant_invitations",
        ["tenant_id", "email"],
        unique=True,
        schema=_SCHEMA,
        postgresql_where=sa.text("accepted_at IS NULL AND revoked_at IS NULL"),
    )
    op.create_table(
        "tenant_onboarding_skips",
        sa.Column("tenant_id", sa.Uuid(), _tenant_fk(), primary_key=True),
        sa.Column("section", sa.Text(), primary_key=True),
        sa.Column("skipped_at", sa.DateTime(timezone=True), nullable=False),
        schema=_SCHEMA,
    )
    op.execute(sa.text(_GRANTS))
    for table in _TENANT_TABLES:
        for statement in _tenant_policies(table):
            op.execute(sa.text(statement))
    for statement in _EXTRA_POLICIES.values():
        op.execute(sa.text(statement))


def downgrade() -> None:
    for name, table in _EXTRA_POLICY_TABLES.items():
        op.execute(sa.text(f"DROP POLICY IF EXISTS {name} ON public.{table}"))
    op.drop_table("tenant_onboarding_skips", schema=_SCHEMA)
    op.drop_index("tenant_invitations_open_unique", table_name="tenant_invitations", schema=_SCHEMA)
    op.drop_index("tenant_invitations_tenant_idx", table_name="tenant_invitations", schema=_SCHEMA)
    op.drop_table("tenant_invitations", schema=_SCHEMA)
    op.drop_index("tenant_branches_tenant_idx", table_name="tenant_branches", schema=_SCHEMA)
    op.drop_table("tenant_branches", schema=_SCHEMA)
    op.drop_table("tenant_profiles", schema=_SCHEMA)
