"""Module access: which tenant has which product module. A row means the tenant has it."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261116_0009"
down_revision: str | None = "20261116_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Name `public`: see 20261113_0003 for why an unqualified name is unsafe here.
_SCHEMA = "public"

_STAFF = "current_setting('app.principal_kind', true) = 'staff'"
_IN_MY_TENANTS = (
    "tenant_id::text = ANY ("
    "string_to_array(coalesce(current_setting('app.tenant_ids', true), ''), ','))"
)

_STATEMENTS = (
    "ALTER TABLE public.tenant_modules ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.tenant_modules FORCE ROW LEVEL SECURITY",
    # A tenant's people may see what their tenant has. Only staff may change it.
    f"""
    CREATE POLICY tenant_modules_select ON public.tenant_modules
    FOR SELECT USING ({_STAFF} OR {_IN_MY_TENANTS})
    """,
    f"""
    CREATE POLICY tenant_modules_insert ON public.tenant_modules
    FOR INSERT WITH CHECK ({_STAFF})
    """,
    f"""
    CREATE POLICY tenant_modules_delete ON public.tenant_modules
    FOR DELETE USING ({_STAFF})
    """,
)

_GRANTS = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'connect_app') THEN
    GRANT SELECT, INSERT, DELETE ON TABLE public.tenant_modules TO connect_app;
  END IF;
END
$$
"""


def upgrade() -> None:
    op.create_table(
        "tenant_modules",
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("public.tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("module_key", sa.Text(), nullable=False),
        sa.Column("enabled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("enabled_by", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "module_key", name="tenant_modules_pkey"),
        schema=_SCHEMA,
    )
    op.execute(sa.text(_GRANTS))
    for statement in _STATEMENTS:
        op.execute(sa.text(statement))


def downgrade() -> None:
    op.drop_table("tenant_modules", schema=_SCHEMA)
