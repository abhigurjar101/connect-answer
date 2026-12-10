"""Check runs, re-evaluations and rule set end dates (wave 3, check engine).

- `rules_rule_sets.effective_to` (new, empty): the last day an approved version applies.
  Empty for every row today, so nothing changes until a person sets an end date.
- `rules_rule_set_history.action` gains `restored` (an old version copied back as a draft)
  and `ended` (an end date set).
- `rules_check_runs` (new): each time the checks of an order ran (at completion, at claim,
  on an event, on a schedule, on a re-evaluation or when a person asked), with every line's
  shared result and the versions in force: rule sets, settings, fee schedule and contract,
  claim route. Only ever added to.
- `rules_reevaluations` (new): a re-evaluation of open orders after a rule or setting
  change. It reports what would now fail; it never changes an order.

Revision ID: t_0104
Revises: t_0103
Create Date: 2026-12-07
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0104"
down_revision: str | None = "t_0103"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.rules_rule_sets ADD COLUMN effective_to date;
ALTER TABLE public.rules_rule_sets ADD CONSTRAINT rules_rule_sets_effective_to
    CHECK (effective_to IS NULL OR effective_from IS NULL OR effective_to >= effective_from);

ALTER TABLE public.rules_rule_set_history DROP CONSTRAINT rules_rule_set_history_action;
ALTER TABLE public.rules_rule_set_history ADD CONSTRAINT rules_rule_set_history_action
    CHECK (action IN ('created', 'proposed', 'changed', 'approved', 'retired', 'superseded',
                      'moved', 'restored', 'ended'));

CREATE FUNCTION public.rules_check_runs_kept() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'check runs are only added to';
END;
$$;

CREATE TABLE public.rules_check_runs (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    claim_id uuid,
    trigger text NOT NULL CONSTRAINT rules_check_runs_trigger
        CHECK (trigger IN ('completion', 'claim', 'reevaluation', 'event', 'schedule',
                           'request')),
    at timestamptz NOT NULL,
    status text NOT NULL DEFAULT '',
    lines jsonb NOT NULL DEFAULT '[]'::jsonb,
    pins jsonb NOT NULL DEFAULT '{}'::jsonb,
    by_user uuid,
    reevaluation_id uuid,
    note text NOT NULL DEFAULT ''
);
CREATE INDEX rules_check_runs_order_idx ON public.rules_check_runs (tenant_id, order_id, at DESC);
CREATE INDEX rules_check_runs_day_idx ON public.rules_check_runs (tenant_id, at DESC);
CREATE TRIGGER rules_check_runs_no_update BEFORE UPDATE OR DELETE ON public.rules_check_runs
    FOR EACH ROW EXECUTE FUNCTION public.rules_check_runs_kept();

CREATE TABLE public.rules_reevaluations (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    state text NOT NULL CONSTRAINT rules_reevaluations_state
        CHECK (state IN ('running', 'done', 'failed')),
    reason text NOT NULL DEFAULT '',
    scope jsonb NOT NULL DEFAULT '{}'::jsonb,
    rule_set_id uuid,
    check_key text NOT NULL DEFAULT '',
    started_at timestamptz NOT NULL,
    finished_at timestamptz,
    by_user uuid,
    scanned integer NOT NULL DEFAULT 0,
    limited boolean NOT NULL DEFAULT false,
    orders jsonb NOT NULL DEFAULT '[]'::jsonb,
    error text NOT NULL DEFAULT ''
);
CREATE INDEX rules_reevaluations_tenant_idx
    ON public.rules_reevaluations (tenant_id, started_at DESC);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
