"""The eligibility provider's payer catalogue and its call budget.

Both belong to the provider, not to an organization, so they live in the shared platform
database:

- `eligibility_payer_catalogue`: each payer the provider lists, whether it reaches it for
  eligibility, and the payer's rules for a request (required fields, validation rules)
  once a check needed them. Refreshed by a scheduled job. Business data, no patient data.
- `eligibility_call_budget`: calls taken per provider per second and per day, so the
  provider's limits hold across every process. Every call counts, sign-in and polling too.

Revision ID: pl_0005
Revises: pl_0004
Create Date: 2026-11-28
"""

from collections.abc import Sequence

from alembic import op

revision: str = "pl_0005"
down_revision: str | None = "pl_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.eligibility_payer_catalogue (
    source varchar(40) NOT NULL,
    payer_id varchar(80) NOT NULL,
    name varchar(200) NOT NULL,
    eligibility boolean,
    refreshed_at timestamptz NOT NULL,
    rules jsonb,
    rules_at timestamptz,
    wanted_at timestamptz,
    PRIMARY KEY (source, payer_id)
);
CREATE INDEX eligibility_payer_catalogue_upper_idx
    ON public.eligibility_payer_catalogue (source, upper(payer_id));
CREATE INDEX eligibility_payer_catalogue_wanted_idx
    ON public.eligibility_payer_catalogue (source, wanted_at)
    WHERE wanted_at IS NOT NULL;

CREATE TABLE public.eligibility_call_budget (
    source varchar(40) NOT NULL,
    window_kind varchar(8) NOT NULL
        CONSTRAINT eligibility_call_budget_kind CHECK (window_kind IN ('second', 'day')),
    window_start timestamptz NOT NULL,
    calls integer NOT NULL CONSTRAINT eligibility_call_budget_calls CHECK (calls >= 0),
    PRIMARY KEY (source, window_kind, window_start)
);

GRANT SELECT, INSERT, UPDATE, DELETE ON public.eligibility_payer_catalogue,
    public.eligibility_call_budget TO connect_app;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
