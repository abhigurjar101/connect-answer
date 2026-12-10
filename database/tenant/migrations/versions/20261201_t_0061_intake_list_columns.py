"""Plain columns beside an Intake order's sealed values, so its lists page and count in
the database (volume test, 1 December 2026).

The board, the work list, Live, My work and the report opened every open order whole to
filter, count and sort it: about 2,600 orders and 1 to 3 seconds a request at one
client's volume. What they need of the sealed values is now kept beside them, written on
every save of the order:

- `confidence`: the order's confidence (`overall`), for the board's and the work list's
  confidence filter and counts.
- `name_prints`: keyed fingerprints (hex) of the patient's name words and date of birth as
  read on the order, the way `contacts` keeps its name fingerprints, for the board's
  patient search. No name is stored.
- `field_counts`: for each level the AI gave (high, medium, low), how many fields got it
  and how many a person changed, and how many fields a person set or confirmed: the
  Numbers page's calibration.

All three are empty on an order saved before this. The list reads open such an order as
they did before; the scheduler's pass fills them, a few hundred orders a pass.

Forward-only.

Revision ID: t_0061
Revises: t_0060
Create Date: 2026-12-01
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0061"
down_revision: str | None = "t_0060"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_cases
    ADD COLUMN IF NOT EXISTS confidence text,
    ADD COLUMN IF NOT EXISTS name_prints text[],
    ADD COLUMN IF NOT EXISTS field_counts jsonb;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
