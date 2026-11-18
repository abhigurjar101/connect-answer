"""Outbox delivery: retry schedule, a failed mark, and events that belong to no tenant."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261116_0004"
down_revision: str | None = "20261113_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Name `public`: see 20261113_0003 for why an unqualified name is unsafe here.
_SCHEMA = "public"
_TABLE = "messaging_outbox"


def upgrade() -> None:
    op.add_column(
        _TABLE,
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        schema=_SCHEMA,
    )
    op.add_column(
        _TABLE,
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=True),
        schema=_SCHEMA,
    )
    # A platform event (an account email, for example) belongs to no tenant. The existing
    # policies compare tenant_id to the caller's tenants, so a null row matches no client
    # and only the staff kind can read or write it.
    op.alter_column(_TABLE, "tenant_id", existing_type=sa.Uuid(), nullable=True, schema=_SCHEMA)


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM public.messaging_outbox WHERE tenant_id IS NULL"))
    op.alter_column(_TABLE, "tenant_id", existing_type=sa.Uuid(), nullable=False, schema=_SCHEMA)
    op.drop_column(_TABLE, "failed_at", schema=_SCHEMA)
    op.drop_column(_TABLE, "next_attempt_at", schema=_SCHEMA)
