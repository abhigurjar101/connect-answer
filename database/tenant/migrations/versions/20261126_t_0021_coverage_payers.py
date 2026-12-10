"""Payers move from Intake to the shared `coverage` module (wave 1, step 4).

`intake_payers` becomes `coverage_payers`; its key and its check on the days to appeal are
renamed to match. It gains `source` (every payer so far was added by a person) and
`legacy_id` for loading the existing product's payers later. The payer type list now
belongs to coverage, so a client's saved values for it move from the owner "intake" to
"coverage" in `reference_lists`. Intake's cases, orders and authorizations keep the payer's
id, with no foreign key between the modules. The table is renamed, not copied: only
development data exists.

Revision ID: t_0021
Revises: t_0020
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0021"
down_revision: str | None = "t_0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_payers RENAME TO coverage_payers;
ALTER TABLE public.coverage_payers RENAME CONSTRAINT intake_payers_pkey TO coverage_payers_pkey;
ALTER TABLE public.coverage_payers
    RENAME CONSTRAINT intake_payers_appeal_days TO coverage_payers_appeal_days;
ALTER TABLE public.coverage_payers
    ADD COLUMN source text NOT NULL DEFAULT 'person',
    ADD COLUMN legacy_id text;

UPDATE public.reference_lists SET owner = 'coverage'
    WHERE owner = 'intake' AND key IN ('payer_type');
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
