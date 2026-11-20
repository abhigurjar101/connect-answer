"""Opens, clicks and replies on test emails.

Test emails now carry the open image and tracked links, and replies to them are read, so
a business can try the whole loop before writing to real leads. These rows are marked
`is_test`: the Results tab shows them only when test emails are included, the weekly
report never counts them, and a test reply never changes a lead or makes it a hot lead.

Revision ID: t_0008
Revises: t_0007
Create Date: 2026-11-22
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0008"
down_revision: str | None = "t_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.sales_events ADD COLUMN is_test boolean NOT NULL DEFAULT false;
ALTER TABLE public.sales_replies ADD COLUMN is_test boolean NOT NULL DEFAULT false;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
