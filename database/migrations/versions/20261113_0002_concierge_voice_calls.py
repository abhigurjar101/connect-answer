"""Record of website voice call requests and the consent behind each one."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261113_0002"
down_revision: str | None = "20261112_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# The owner role is named `connect` and a `connect` schema exists, so an unqualified name
# would land in that schema, where the application role does not look. Name `public`.
_SCHEMA = "public"


def upgrade() -> None:
    op.create_table(
        "concierge_voice_calls",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("phone", sa.Text(), nullable=False),
        sa.Column("first_name", sa.Text(), nullable=False),
        sa.Column("consent_version", sa.Text(), nullable=False),
        sa.Column("consented_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("client_hash", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("provider_call_id", sa.Text(), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('requested', 'placed', 'failed')",
            name="concierge_voice_calls_status",
        ),
        schema=_SCHEMA,
    )
    op.create_index(
        "concierge_voice_calls_phone_idx",
        "concierge_voice_calls",
        ["phone", "created_at"],
        schema=_SCHEMA,
    )
    op.create_index(
        "concierge_voice_calls_created_idx",
        "concierge_voice_calls",
        ["created_at"],
        schema=_SCHEMA,
    )
    # Website data, not tenant data: no tenant id and no row-level security.
    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
              IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'connect_app') THEN
                GRANT SELECT, INSERT, UPDATE ON TABLE public.concierge_voice_calls TO connect_app;
              END IF;
            END
            $$
            """
        )
    )


def downgrade() -> None:
    op.drop_index(
        "concierge_voice_calls_created_idx", table_name="concierge_voice_calls", schema=_SCHEMA
    )
    op.drop_index(
        "concierge_voice_calls_phone_idx", table_name="concierge_voice_calls", schema=_SCHEMA
    )
    op.drop_table("concierge_voice_calls", schema=_SCHEMA)
