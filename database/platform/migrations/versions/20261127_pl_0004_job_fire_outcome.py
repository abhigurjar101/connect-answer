"""A job run that worked organization by organization says how that went.

`partial` joins the run states: some organizations failed, the rest were done. The counts
and, per failed organization, its id and the error's type name are kept with the run; never
the error's message.

Revision ID: pl_0004
Revises: pl_0003
Create Date: 2026-11-27
"""

from collections.abc import Sequence

from alembic import op

revision: str = "pl_0004"
down_revision: str | None = "pl_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.job_fire DROP CONSTRAINT job_fire_state;
ALTER TABLE public.job_fire ADD CONSTRAINT job_fire_state
    CHECK (state IN ('running', 'succeeded', 'partial', 'failed', 'misfired'));
ALTER TABLE public.job_fire
    ADD COLUMN organizations_tried integer,
    ADD COLUMN organizations_done integer,
    ADD COLUMN organizations_failed integer,
    -- [{"tenant_id": ..., "error_type": ...}] for each organization that failed.
    ADD COLUMN failed_organizations jsonb;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
