"""Registration: one-time tokens, accepted terms, tenant lifecycle, and a sign-up path
through row-level security."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261116_0006"
down_revision: str | None = "20261116_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Name `public`: see 20261113_0003 for why an unqualified name is unsafe here.
_SCHEMA = "public"

_ORGANIZATION_TYPES = (
    "'hospital', 'clinic', 'healthcare_group', 'private_practice', 'dme_provider', "
    "'other_healthcare', 'business'"
)
_LIFECYCLE = (
    "'pending_verification', 'onboarding', 'pending_approval', 'active', 'suspended', 'archived'"
)

# Sign-up, email verification, and password reset run before anyone is signed in. They set
# `app.principal_kind` to `registration`. That kind can do exactly four things:
# create one tenant that is still pending verification, make its creator the owner, move
# that tenant on to onboarding once the email is verified, and queue a platform event.
_POLICIES = {
    "tenants_registration_insert": """
        CREATE POLICY tenants_registration_insert ON public.tenants
        FOR INSERT
        WITH CHECK (
          current_setting('app.principal_kind', true) = 'registration'
          AND lifecycle_status = 'pending_verification'
          AND id::text = current_setting('app.tenant_id', true)
        )
    """,
    "tenants_registration_verify": """
        CREATE POLICY tenants_registration_verify ON public.tenants
        FOR UPDATE
        USING (
          current_setting('app.principal_kind', true) = 'registration'
          AND lifecycle_status = 'pending_verification'
          AND id::text = current_setting('app.tenant_id', true)
        )
        WITH CHECK (
          current_setting('app.principal_kind', true) = 'registration'
          AND lifecycle_status = 'onboarding'
        )
    """,
    "tenant_memberships_registration_insert": """
        CREATE POLICY tenant_memberships_registration_insert ON public.tenant_memberships
        FOR INSERT
        WITH CHECK (
          current_setting('app.principal_kind', true) = 'registration'
          AND role = 'owner'
          AND tenant_id::text = current_setting('app.tenant_id', true)
          AND user_id::text = current_setting('app.user_id', true)
        )
    """,
    "messaging_outbox_registration_insert": """
        CREATE POLICY messaging_outbox_registration_insert ON public.messaging_outbox
        FOR INSERT
        WITH CHECK (
          current_setting('app.principal_kind', true) = 'registration'
          AND tenant_id IS NULL
        )
    """,
}
_POLICY_TABLES = {
    "tenants_registration_insert": "tenants",
    "tenants_registration_verify": "tenants",
    "tenant_memberships_registration_insert": "tenant_memberships",
    "messaging_outbox_registration_insert": "messaging_outbox",
}

_GRANTS = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'connect_app') THEN
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.user_tokens TO connect_app;
  END IF;
END
$$
"""


def upgrade() -> None:
    op.create_table(
        "user_tokens",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("public.users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("token_hash", name="user_tokens_token_unique"),
        sa.CheckConstraint(
            "purpose IN ('verify_email', 'reset_password')", name="user_tokens_purpose"
        ),
        schema=_SCHEMA,
    )
    op.create_index("user_tokens_user_idx", "user_tokens", ["user_id", "purpose"], schema=_SCHEMA)
    op.execute(sa.text(_GRANTS))

    op.add_column(
        "users",
        sa.Column("terms_version", sa.Text(), nullable=False, server_default=""),
        schema=_SCHEMA,
    )
    op.add_column(
        "users",
        sa.Column("terms_accepted_at", sa.DateTime(timezone=True), nullable=True),
        schema=_SCHEMA,
    )

    # The defaults keep staff-created tenants, seed data, and plain SQL inserts working.
    # Sign-up sets every one of these columns itself.
    op.add_column(
        "tenants",
        sa.Column(
            "code",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'CA-' || upper(substr(md5(gen_random_uuid()::text), 1, 8))"),
        ),
        schema=_SCHEMA,
    )
    op.add_column(
        "tenants",
        sa.Column("organization_type", sa.Text(), nullable=False, server_default="business"),
        schema=_SCHEMA,
    )
    op.add_column(
        "tenants",
        sa.Column("lifecycle_status", sa.Text(), nullable=False, server_default="active"),
        schema=_SCHEMA,
    )
    op.execute(
        sa.text(
            "UPDATE public.tenants SET organization_type = 'other_healthcare' "
            "WHERE healthcare_enabled"
        )
    )
    op.create_unique_constraint("tenants_code_unique", "tenants", ["code"], schema=_SCHEMA)
    op.create_check_constraint(
        "tenants_organization_type",
        "tenants",
        f"organization_type IN ({_ORGANIZATION_TYPES})",
        schema=_SCHEMA,
    )
    op.create_check_constraint(
        "tenants_lifecycle_status",
        "tenants",
        f"lifecycle_status IN ({_LIFECYCLE})",
        schema=_SCHEMA,
    )
    op.create_index("tenants_lifecycle_idx", "tenants", ["lifecycle_status"], schema=_SCHEMA)
    for statement in _POLICIES.values():
        op.execute(sa.text(statement))


def downgrade() -> None:
    for name, table in _POLICY_TABLES.items():
        op.execute(sa.text(f"DROP POLICY IF EXISTS {name} ON public.{table}"))
    op.drop_index("tenants_lifecycle_idx", table_name="tenants", schema=_SCHEMA)
    op.drop_constraint("tenants_lifecycle_status", "tenants", schema=_SCHEMA)
    op.drop_constraint("tenants_organization_type", "tenants", schema=_SCHEMA)
    op.drop_constraint("tenants_code_unique", "tenants", schema=_SCHEMA)
    op.drop_column("tenants", "lifecycle_status", schema=_SCHEMA)
    op.drop_column("tenants", "organization_type", schema=_SCHEMA)
    op.drop_column("tenants", "code", schema=_SCHEMA)
    op.drop_column("users", "terms_accepted_at", schema=_SCHEMA)
    op.drop_column("users", "terms_version", schema=_SCHEMA)
    op.drop_index("user_tokens_user_idx", table_name="user_tokens", schema=_SCHEMA)
    op.drop_table("user_tokens", schema=_SCHEMA)
