"""Initial tenant registry, memberships, and messaging tables."""

from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261112_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DATABASE = Path(__file__).resolve().parents[2]
_POLICIES = (
    "tenants_select",
    "tenants_insert",
    "tenants_update",
    "tenants_delete",
    "tenant_memberships_select",
    "tenant_memberships_modify",
    "messaging_outbox_select",
    "messaging_outbox_modify",
    "messaging_inbox_select",
    "messaging_inbox_modify",
)
_POLICY_TABLES = {
    "tenants_select": "tenants",
    "tenants_insert": "tenants",
    "tenants_update": "tenants",
    "tenants_delete": "tenants",
    "tenant_memberships_select": "tenant_memberships",
    "tenant_memberships_modify": "tenant_memberships",
    "messaging_outbox_select": "messaging_outbox",
    "messaging_outbox_modify": "messaging_outbox",
    "messaging_inbox_select": "messaging_inbox",
    "messaging_inbox_modify": "messaging_inbox",
}


def _statements(path: Path) -> list[str]:
    script = path.read_text(encoding="utf-8")
    statements: list[str] = []
    current: list[str] = []
    in_dollar = False
    index = 0
    while index < len(script):
        if script.startswith("$$", index):
            in_dollar = not in_dollar
            current.append("$$")
            index += 2
            continue
        character = script[index]
        if character == ";" and not in_dollar:
            statement = "".join(current).strip()
            if _has_sql(statement):
                statements.append(statement)
            current = []
        else:
            current.append(character)
        index += 1
    tail = "".join(current).strip()
    if _has_sql(tail):
        statements.append(tail)
    return statements


def _has_sql(statement: str) -> bool:
    for line in statement.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("--"):
            return True
    return False


def _execute_sql_file(path: Path) -> None:
    for statement in _statements(path):
        op.execute(sa.text(statement))


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("healthcare_enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("slug", name="tenants_slug_unique"),
    )
    op.create_table(
        "tenant_memberships",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "role IN ('owner', 'admin', 'member')",
            name="tenant_memberships_role",
        ),
        sa.UniqueConstraint("tenant_id", "user_id", name="tenant_memberships_user_unique"),
    )
    op.create_index("tenant_memberships_tenant_idx", "tenant_memberships", ["tenant_id"])
    op.create_table(
        "messaging_outbox",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index(
        "messaging_outbox_unpublished_idx",
        "messaging_outbox",
        ["occurred_at"],
        postgresql_where=sa.text("published_at IS NULL"),
    )
    op.create_table(
        "messaging_inbox",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "message_id", name="messaging_inbox_dedupe"),
    )
    _execute_sql_file(_DATABASE / "connect" / "functions" / "touch_updated_at.sql")
    op.execute(
        sa.text(
            """
            CREATE TRIGGER tenants_touch_updated_at
            BEFORE UPDATE ON tenants
            FOR EACH ROW
            EXECUTE FUNCTION connect.touch_updated_at()
            """
        )
    )
    _execute_sql_file(_DATABASE / "connect" / "security" / "rls.sql")
    _execute_sql_file(_DATABASE / "connect" / "security" / "grants.sql")


def downgrade() -> None:
    for policy in _POLICIES:
        table = _POLICY_TABLES[policy]
        op.execute(sa.text(f"DROP POLICY IF EXISTS {policy} ON {table}"))
    op.execute(sa.text("DROP TRIGGER IF EXISTS tenants_touch_updated_at ON tenants"))
    op.execute(sa.text("DROP FUNCTION IF EXISTS connect.touch_updated_at()"))
    op.execute(sa.text("DROP SCHEMA IF EXISTS connect"))
    op.drop_table("messaging_inbox")
    op.drop_index("messaging_outbox_unpublished_idx", table_name="messaging_outbox")
    op.drop_table("messaging_outbox")
    op.drop_index("tenant_memberships_tenant_idx", table_name="tenant_memberships")
    op.drop_table("tenant_memberships")
    op.drop_table("tenants")
