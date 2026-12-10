"""CRM (wave 6, step 1): accounts, the people at them, activities, visit plans and their
stops, goals, history and settings.

New tables, all named for the module; nothing moves from another module (`outreach` keeps
Sam's leads, the people Sam writes to, which are not a client's referral sources):

- `crm_accounts`: the relationship with one directory person or place (no key into
  `directory`): owner, territory, tier and status. One account per directory record.
- `crm_account_contacts`: the people at an account and their role.
- `crm_activities`: visits, calls, emails, lunches, drop-offs and notes, with outcome and
  follow-up; the notes are sealed. Only ever added.
- `crm_visit_plans`, `crm_visit_stops`: a rep's stops for one day, a stop optionally with
  an appointment booked in scheduling (no key into scheduling). One live plan per rep and
  day.
- `crm_goals`: a target per rep, measure and period.
- `crm_status_history`: every status move of an account or a visit plan. Only ever added.
- `crm_settings`: the "gone quiet" rule and whether it raises a "Needs you" item.

`workqueue_items` may now be raised by crm. Forward-only.

Revision ID: t_0040
Revises: t_0039
Create Date: 2026-11-27
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0040"
down_revision: str | None = "t_0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.crm_accounts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    directory_kind text NOT NULL
        CONSTRAINT crm_accounts_kind CHECK (directory_kind IN ('person', 'place')),
    directory_id uuid NOT NULL,
    status text NOT NULL
        CONSTRAINT crm_accounts_status CHECK (status IN ('prospect', 'active', 'dormant', 'lost')),
    owner_user_id uuid,
    territory text NOT NULL DEFAULT '',
    tier text NOT NULL DEFAULT 'b' CONSTRAINT crm_accounts_tier CHECK (tier IN ('a', 'b', 'c')),
    status_reason text NOT NULL DEFAULT '',
    quiet_alerted_at timestamptz,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    source text NOT NULL CONSTRAINT crm_accounts_source CHECK (source IN ('person', 'legacy')),
    legacy_id text,
    CONSTRAINT crm_accounts_lost CHECK (status <> 'lost' OR status_reason <> '')
);
CREATE UNIQUE INDEX crm_accounts_one_per_record
    ON public.crm_accounts (tenant_id, directory_kind, directory_id);
CREATE INDEX crm_accounts_status_idx ON public.crm_accounts (tenant_id, status, updated_at);
CREATE INDEX crm_accounts_owner_idx ON public.crm_accounts (tenant_id, owner_user_id);

CREATE TABLE public.crm_account_contacts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    account_id uuid NOT NULL REFERENCES public.crm_accounts (id),
    name text NOT NULL CONSTRAINT crm_account_contacts_name CHECK (name <> ''),
    role text NOT NULL DEFAULT '',
    phone text NOT NULL DEFAULT '',
    email text NOT NULL DEFAULT '',
    directory_person_id uuid,
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    source text NOT NULL
        CONSTRAINT crm_account_contacts_source CHECK (source IN ('person', 'legacy')),
    legacy_id text
);
CREATE INDEX crm_account_contacts_account_idx
    ON public.crm_account_contacts (tenant_id, account_id);

CREATE TABLE public.crm_activities (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    account_id uuid NOT NULL REFERENCES public.crm_accounts (id),
    seq bigint GENERATED ALWAYS AS IDENTITY,
    kind text NOT NULL CONSTRAINT crm_activities_kind
        CHECK (kind IN ('visit', 'call', 'email', 'lunch', 'drop_off', 'note')),
    occurred_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL,
    by_user uuid,
    outcome text NOT NULL DEFAULT '',
    notes_sealed bytea,
    follow_up_on date,
    contact_id uuid REFERENCES public.crm_account_contacts (id),
    task_id uuid,
    stop_id uuid,
    source text NOT NULL CONSTRAINT crm_activities_source CHECK (source IN ('person', 'legacy')),
    legacy_id text,
    CONSTRAINT crm_activities_follow_up CHECK (follow_up_on IS NULL
        OR follow_up_on >= (occurred_at AT TIME ZONE 'UTC')::date - 1)
);
CREATE INDEX crm_activities_account_idx
    ON public.crm_activities (tenant_id, account_id, occurred_at);
CREATE INDEX crm_activities_by_idx ON public.crm_activities (tenant_id, by_user, occurred_at);

CREATE TABLE public.crm_visit_plans (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    rep_user_id uuid NOT NULL,
    day date NOT NULL,
    status text NOT NULL
        CONSTRAINT crm_visit_plans_status CHECK (status IN ('planned', 'done', 'cancelled')),
    notes text NOT NULL DEFAULT '',
    status_reason text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    source text NOT NULL CONSTRAINT crm_visit_plans_source CHECK (source IN ('person', 'legacy')),
    legacy_id text,
    CONSTRAINT crm_visit_plans_cancelled CHECK (status <> 'cancelled' OR status_reason <> '')
);
CREATE UNIQUE INDEX crm_visit_plans_one_per_day
    ON public.crm_visit_plans (tenant_id, rep_user_id, day) WHERE status <> 'cancelled';

CREATE TABLE public.crm_visit_stops (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    plan_id uuid NOT NULL REFERENCES public.crm_visit_plans (id),
    account_id uuid NOT NULL REFERENCES public.crm_accounts (id),
    position integer NOT NULL CONSTRAINT crm_visit_stops_position CHECK (position >= 1),
    planned_at time,
    minutes integer NOT NULL CONSTRAINT crm_visit_stops_minutes CHECK (minutes BETWEEN 5 AND 480),
    status text NOT NULL
        CONSTRAINT crm_visit_stops_status CHECK (status IN ('planned', 'visited', 'skipped')),
    reason text NOT NULL DEFAULT '',
    appointment_id uuid,
    activity_id uuid REFERENCES public.crm_activities (id),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT crm_visit_stops_visited CHECK ((status = 'visited') = (activity_id IS NOT NULL)),
    CONSTRAINT crm_visit_stops_skipped CHECK (status <> 'skipped' OR reason <> '')
);
CREATE INDEX crm_visit_stops_plan_idx ON public.crm_visit_stops (tenant_id, plan_id, position);

CREATE TABLE public.crm_goals (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    rep_user_id uuid NOT NULL,
    metric text NOT NULL CONSTRAINT crm_goals_metric
        CHECK (metric IN ('referrals', 'visits', 'activities', 'new_accounts')),
    period_start date NOT NULL,
    period_end date NOT NULL,
    target integer NOT NULL CONSTRAINT crm_goals_target CHECK (target >= 1),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    CONSTRAINT crm_goals_period CHECK (period_start <= period_end)
);
CREATE UNIQUE INDEX crm_goals_one_per_period
    ON public.crm_goals (tenant_id, rep_user_id, metric, period_start);

CREATE TABLE public.crm_status_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    record_kind text NOT NULL
        CONSTRAINT crm_status_history_kind CHECK (record_kind IN ('account', 'visit_plan')),
    record_id uuid NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    from_status text,
    to_status text NOT NULL,
    at timestamptz NOT NULL,
    origin text NOT NULL
        CONSTRAINT crm_status_history_origin CHECK (origin IN ('person', 'system')),
    by_user uuid,
    reason text NOT NULL DEFAULT ''
);
CREATE INDEX crm_status_history_idx
    ON public.crm_status_history (tenant_id, record_kind, record_id, at, seq);

CREATE TABLE public.crm_settings (
    tenant_id uuid PRIMARY KEY,
    quiet_days integer NOT NULL CONSTRAINT crm_settings_quiet CHECK (quiet_days BETWEEN 7 AND 365),
    history_days integer NOT NULL
        CONSTRAINT crm_settings_history CHECK (history_days BETWEEN 30 AND 730),
    min_referrals integer NOT NULL
        CONSTRAINT crm_settings_min CHECK (min_referrals BETWEEN 1 AND 1000),
    alerts boolean NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

CREATE FUNCTION public.crm_kept() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'this record cannot be changed' USING ERRCODE = 'restrict_violation';
END;
$$;
CREATE TRIGGER crm_activities_kept
    BEFORE UPDATE OR DELETE ON public.crm_activities
    FOR EACH ROW EXECUTE FUNCTION public.crm_kept();
CREATE TRIGGER crm_status_history_kept
    BEFORE UPDATE OR DELETE ON public.crm_status_history
    FOR EACH ROW EXECUTE FUNCTION public.crm_kept();

ALTER TABLE public.workqueue_items DROP CONSTRAINT workqueue_items_source;
ALTER TABLE public.workqueue_items ADD CONSTRAINT workqueue_items_source
    CHECK (source IN ('person', 'intake', 'orders', 'scheduling', 'inventory', 'billing',
                      'resupply', 'compliance', 'crm', 'legacy'));
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
