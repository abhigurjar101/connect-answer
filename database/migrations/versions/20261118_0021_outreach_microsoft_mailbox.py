"""Outreach: Sam can send from a Microsoft 365 or Outlook mailbox as well as Google.

A mailbox row now says which provider it is, whether it is the person's own mailbox or a
shared one they send as, who signed in, and whether it is a personal Outlook.com account.
A shared mailbox the person may not send as yet waits in `needs_it_setup`.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261118_0021"
down_revision: str | None = "20261118_0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA = "public"
_TABLE = "sales_mailboxes"


def upgrade() -> None:
    op.add_column(
        _TABLE,
        sa.Column("provider", sa.Text(), nullable=False, server_default="google"),
        schema=_SCHEMA,
    )
    op.add_column(
        _TABLE,
        sa.Column("mailbox_type", sa.Text(), nullable=False, server_default="own"),
        schema=_SCHEMA,
    )
    op.add_column(
        _TABLE,
        sa.Column("connected_user", sa.Text(), nullable=False, server_default=""),
        schema=_SCHEMA,
    )
    op.add_column(
        _TABLE,
        sa.Column("personal", sa.Boolean(), nullable=False, server_default=sa.false()),
        schema=_SCHEMA,
    )
    op.add_column(
        _TABLE,
        sa.Column("wants_read", sa.Boolean(), nullable=False, server_default=sa.true()),
        schema=_SCHEMA,
    )
    op.create_check_constraint(
        "sales_mailboxes_provider",
        _TABLE,
        "provider IN ('google', 'microsoft')",
        schema=_SCHEMA,
    )
    op.create_check_constraint(
        "sales_mailboxes_type",
        _TABLE,
        "mailbox_type IN ('own', 'shared')",
        schema=_SCHEMA,
    )
    op.drop_constraint("sales_mailboxes_state", _TABLE, schema=_SCHEMA, type_="check")
    op.create_check_constraint(
        "sales_mailboxes_state",
        _TABLE,
        "state IN ('app_saved', 'connected', 'needs_reconnect', 'needs_it_setup')",
        schema=_SCHEMA,
    )


def downgrade() -> None:
    # Microsoft mailboxes cannot be kept by the older code, which knows only Google.
    op.execute(f"DELETE FROM {_SCHEMA}.{_TABLE} WHERE provider = 'microsoft'")
    op.execute(
        f"UPDATE {_SCHEMA}.{_TABLE} SET state = 'needs_reconnect' WHERE state = 'needs_it_setup'"
    )
    op.drop_constraint("sales_mailboxes_state", _TABLE, schema=_SCHEMA, type_="check")
    op.create_check_constraint(
        "sales_mailboxes_state",
        _TABLE,
        "state IN ('app_saved', 'connected', 'needs_reconnect')",
        schema=_SCHEMA,
    )
    op.drop_constraint("sales_mailboxes_type", _TABLE, schema=_SCHEMA, type_="check")
    op.drop_constraint("sales_mailboxes_provider", _TABLE, schema=_SCHEMA, type_="check")
    for column in ("wants_read", "personal", "connected_user", "mailbox_type", "provider"):
        op.drop_column(_TABLE, column, schema=_SCHEMA)
