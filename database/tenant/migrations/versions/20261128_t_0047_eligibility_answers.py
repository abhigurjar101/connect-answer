"""Eligibility answers: a result names its check, and checks are found by order and batch.

- `coverage_eligibility_results.check_id`: the eligibility check a result came from, so
  Intake's case coverage (kept as a result) can show the check's verdict and link to it.
- Indexes to find an order's checks, a check by its decision, and an organization's
  batches newest first.

The business answers themselves are kept in the check's sealed answer: no new columns.
Forward-only.

Revision ID: t_0047
Revises: t_0046
Create Date: 2026-11-28
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0047"
down_revision: str | None = "t_0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.coverage_eligibility_results ADD COLUMN check_id uuid;
CREATE INDEX coverage_eligibility_results_check_idx
    ON public.coverage_eligibility_results (tenant_id, check_id) WHERE check_id IS NOT NULL;

CREATE INDEX coverage_eligibility_checks_order_idx
    ON public.coverage_eligibility_checks (tenant_id, order_id, completed_at DESC)
    WHERE order_id IS NOT NULL;
CREATE INDEX coverage_eligibility_checks_decision_idx
    ON public.coverage_eligibility_checks (tenant_id, decision, requested_at DESC);
CREATE INDEX coverage_eligibility_batches_list_idx
    ON public.coverage_eligibility_batches (tenant_id, created_at DESC);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
