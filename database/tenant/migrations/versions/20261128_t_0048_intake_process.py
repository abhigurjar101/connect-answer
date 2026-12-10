"""Intake cases remember the client's process they follow.

A client's own intake process is a rule set of the kind `process` kept by `rules`
(`rules_rule_sets`, no new table). Each case keeps:

- `process_id`, `process_version`, `process_name`: the approved version it followed when
  it last moved (null and 0 for the built-in process).
- `entered`: the stage whose entry was last handled (custom steps, rules on entering).
- `step_since`: when the case entered its current stage, for the step time limits.
- `custom_step`: the key of the custom step the case waits at, within its stage.
- `priority`, `assigned_role`, `board`: what a process rule set on the case.

The eligibility facts a case used are kept in its sealed values: no column. Forward-only.

Revision ID: t_0048
Revises: t_0047
Create Date: 2026-11-28
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0048"
down_revision: str | None = "t_0047"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_cases
    ADD COLUMN process_id uuid,
    ADD COLUMN process_version integer NOT NULL DEFAULT 0,
    ADD COLUMN process_name text NOT NULL DEFAULT '',
    ADD COLUMN entered text NOT NULL DEFAULT '',
    ADD COLUMN step_since timestamptz,
    ADD COLUMN custom_step text NOT NULL DEFAULT '',
    ADD COLUMN priority text NOT NULL DEFAULT '',
    ADD COLUMN assigned_role text NOT NULL DEFAULT '',
    ADD COLUMN board text NOT NULL DEFAULT '';
CREATE INDEX intake_cases_process_idx
    ON public.intake_cases (tenant_id, process_id) WHERE process_id IS NOT NULL;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
