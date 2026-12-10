"""An index the Intake volume test showed is missing (1 December 2026: one client with 90
days of history, about 60,000 orders and 54,000 patients).

`contacts_people_first_idx`: a patient searched by name (the order board's search, the
inbox's filing search, Contacts) is matched on the first or the last name's fingerprint.
The last name had an index and the first name did not, so the OR could use neither and
every name search read every patient: 44 ms a query at 54,000 patients, growing with them;
0.2 ms with the index.

Plain CREATE INDEX: a migration runs in a transaction. On a large production database
build it by hand first with CREATE INDEX CONCURRENTLY under the same name, so writes to
contacts are not held while it builds; IF NOT EXISTS here then does nothing.

Forward-only.

Revision ID: t_0060
Revises: t_0059
Create Date: 2026-12-01
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0060"
down_revision: str | None = "t_0059"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE INDEX IF NOT EXISTS contacts_people_first_idx
    ON public.contacts_people (tenant_id, first_hash);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
