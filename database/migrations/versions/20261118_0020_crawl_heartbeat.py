"""Outreach: a website read reports that it is alive, so a read cut off by a restart is
noticed in minutes, not an hour."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261118_0020"
down_revision: str | None = "20261117_0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "sales_brain_crawls",
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        schema="public",
    )


def downgrade() -> None:
    op.drop_column("sales_brain_crawls", "heartbeat_at", schema="public")
