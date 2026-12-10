"""Intake accuracy switches (master prompt v4, workstream 7, and approved safety change 3).

- `intake_accuracy`: one row per organization with its accuracy switches as one JSON
  object: the send permission per channel at Suggest (doctor fax, patient text, patient
  email, patient call), conflicting benefits warn or block, the wrong-patient hard stop,
  delivery review before a retry, the checks before a fax to a doctor, NPI problems that
  stay internal, and the attempts policy. No patient data.

An organization with no row keeps today's behavior (every send channel on, every new stop
off). Intake writes a row with the new defaults when an organization hires it from now on.
Nothing is backfilled.

Revision ID: t_0088
Revises: t_0087
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0088"
down_revision: str | None = "t_0087"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.intake_accuracy (
    tenant_id uuid PRIMARY KEY,
    data jsonb NOT NULL
        CONSTRAINT intake_accuracy_object CHECK (jsonb_typeof(data) = 'object'),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
