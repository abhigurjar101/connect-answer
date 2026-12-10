"""The check catalog's own records (`modules/rules`, master prompt v4 workstreams 2 and 3).

- `rules_check_switches`: one row an organization with its two safety switches (mandatory
  checks locked; a payer's checks add to the order type's) and the starter pack's review.
  An organization made after this revision has no row and both switches on. Every
  organization with records before it (an order, an order check setting or a rule set)
  gets a row with both off, so it keeps today's behavior until a person switches each on.
- `rules_check_choices`: a check the Check Studio switches on for an item code (HCPCS),
  which no existing setting can hold. Nothing is deleted: a choice ends as `restored`.
- `rules_check_history`: every Check Studio change. Only added.

Revision ID: t_0089
Revises: t_0088
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0089"
down_revision: str | None = "t_0088"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.rules_check_switches (
    tenant_id uuid PRIMARY KEY,
    mandatory_lock boolean NOT NULL,
    payer_adds boolean NOT NULL,
    starter text NOT NULL DEFAULT 'needs_review',
    reviewed_by uuid,
    reviewed_at timestamptz,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT rules_check_switches_starter CHECK (starter IN ('needs_review', 'reviewed'))
);

CREATE TABLE public.rules_check_choices (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    check_key text NOT NULL,
    order_check text NOT NULL,
    hcpcs text NOT NULL,
    status text NOT NULL,
    severity text NOT NULL,
    state text NOT NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    updated_by uuid,
    cloned_from uuid,
    note text NOT NULL DEFAULT '',
    CONSTRAINT rules_check_choices_severity
        CHECK (severity IN ('off', 'information', 'warning', 'error')),
    CONSTRAINT rules_check_choices_state CHECK (state IN ('active', 'restored')),
    CONSTRAINT rules_check_choices_hcpcs CHECK (hcpcs ~ '^[A-Z][0-9]{4}$')
);
CREATE UNIQUE INDEX rules_check_choices_active_key
    ON public.rules_check_choices (tenant_id, order_check, hcpcs, status)
    WHERE state = 'active';

CREATE TABLE public.rules_check_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    at timestamptz NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    action text NOT NULL,
    check_key text NOT NULL DEFAULT '',
    by_user uuid,
    detail jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX rules_check_history_tenant_at
    ON public.rules_check_history (tenant_id, at DESC, seq DESC);

CREATE FUNCTION public.rules_check_history_only_added() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'rules_check_history is only added to';
END;
$$;
CREATE TRIGGER rules_check_history_no_change
    BEFORE UPDATE OR DELETE ON public.rules_check_history
    FOR EACH ROW EXECUTE FUNCTION public.rules_check_history_only_added();

-- Organizations with records before this revision keep today's behavior.
INSERT INTO public.rules_check_switches (tenant_id, mandatory_lock, payer_adds, updated_at)
SELECT DISTINCT tenant_id, false, false, now()
FROM (
    SELECT tenant_id FROM public.orders_orders
    UNION SELECT tenant_id FROM public.orders_check_settings
    UNION SELECT tenant_id FROM public.rules_rule_sets
) AS existing;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
