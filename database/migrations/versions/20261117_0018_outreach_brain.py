"""Outreach: Sam's Brain, writing style, and a monthly count of AI use.

The Brain holds facts about a business that Sam may say. `sales_ai_usage` counts uses of
the language model per organization per month, so a limit can be enforced atomically.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261117_0018"
down_revision: str | None = "20261117_0017"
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
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.sales_brain_sources TO connect_app;
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.sales_brain_facts TO connect_app;
    GRANT SELECT, INSERT, UPDATE ON TABLE public.sales_style TO connect_app;
    GRANT SELECT, INSERT, UPDATE ON TABLE public.sales_ai_usage TO connect_app;
  END IF;
END
$$
"""

_TABLES = ("sales_brain_sources", "sales_brain_facts", "sales_style", "sales_ai_usage")


def _tenant() -> sa.Column[sa.Uuid]:
    return sa.Column(
        "tenant_id",
        sa.Uuid(),
        sa.ForeignKey("public.tenants.id", ondelete="CASCADE"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "sales_brain_sources",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('typed', 'website', 'document')", name="sales_brain_sources_kind"
        ),
        schema=_SCHEMA,
    )
    op.create_table(
        "sales_brain_facts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column(
            "source_id",
            sa.Uuid(),
            sa.ForeignKey("public.sales_brain_sources.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("pinned", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('about', 'offer', 'proof', 'objection', 'faq', 'how', 'audience', 'other')",
            name="sales_brain_facts_kind",
        ),
        sa.CheckConstraint("char_length(text) BETWEEN 1 AND 600", name="sales_brain_facts_len"),
        schema=_SCHEMA,
    )
    op.create_index(
        "sales_brain_facts_tenant_idx",
        "sales_brain_facts",
        ["tenant_id", "created_at"],
        schema=_SCHEMA,
    )
    op.create_table(
        "sales_style",
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("public.tenants.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("rules", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        schema=_SCHEMA,
    )
    op.create_table(
        "sales_ai_usage",
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("public.tenants.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("period", sa.Text(), primary_key=True),
        sa.Column("kind", sa.Text(), primary_key=True),
        sa.Column("uses", sa.Integer(), nullable=False),
        schema=_SCHEMA,
    )
    op.execute(sa.text(_GRANTS))
    for table in _TABLES:
        op.execute(sa.text(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY"))
        op.execute(sa.text(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY"))
        op.execute(
            sa.text(
                f"CREATE POLICY {table}_tenant ON public.{table} "
                f"FOR ALL USING {_MINE} WITH CHECK {_MINE}"
            )
        )


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.drop_table(table, schema=_SCHEMA)
