"""Billing pricing (wave 4, step 1): fee schedules with versions, Intake's fee lines moved
here, and the patient share estimates.

- `billing_fee_schedules` (new): one per payer (by the payer's id in coverage) or the
  client's default schedule (no payer), optionally for one branch or one region (a state
  code). One per payer, branch and region.
- `billing_fee_versions` (new): numbered versions of a schedule, each applying from a day
  or from the beginning. Only added: a trigger refuses changing or removing one.
- `intake_fee_lines` is now `billing_fee_lines`: `hcpcs` is `code`, the text days are dates
  (`starts_on`, `ends_on`), the charge is a bigint; new `version_id`, `modifiers` (up to
  four), `allowed_cents`, `rental_month_from`, `rental_month_to` and `position`. The payer
  moves to the schedule: each client's lines become version 1 (from the beginning) of one
  schedule per payer they named. Only added from now on: a trigger refuses changing or
  removing a line.
- `billing_share_estimates` (new): a patient share estimate with every input and step it
  was computed from. Only added.

Revision ID: t_0034
Revises: t_0033
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0034"
down_revision: str | None = "t_0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE FUNCTION public.billing_kept() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'a billing record cannot be changed or removed'
        USING ERRCODE = 'restrict_violation';
END;
$$;

CREATE TABLE public.billing_fee_schedules (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL CONSTRAINT billing_fee_schedules_name CHECK (name <> ''),
    payer_id text NOT NULL DEFAULT '',
    branch_id uuid,
    region text NOT NULL DEFAULT ''
        CONSTRAINT billing_fee_schedules_region CHECK (region ~ '^([A-Z]{2})?$'),
    currency text NOT NULL DEFAULT 'USD'
        CONSTRAINT billing_fee_schedules_currency CHECK (currency ~ '^[A-Z]{3}$'),
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    updated_by uuid,
    source text NOT NULL CONSTRAINT billing_fee_schedules_source
        CHECK (source IN ('person', 'intake', 'legacy')),
    legacy_id text,
    CONSTRAINT billing_fee_schedules_scope_unique
        UNIQUE NULLS NOT DISTINCT (tenant_id, payer_id, branch_id, region),
    CONSTRAINT billing_fee_schedules_one_scope CHECK (branch_id IS NULL OR region = '')
);

CREATE TABLE public.billing_fee_versions (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    schedule_id uuid NOT NULL REFERENCES public.billing_fee_schedules (id),
    number integer NOT NULL CONSTRAINT billing_fee_versions_number CHECK (number >= 1),
    effective_from date,
    note text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    created_by uuid,
    by_module text NOT NULL DEFAULT '',
    CONSTRAINT billing_fee_versions_unique UNIQUE (schedule_id, number)
);

ALTER TABLE public.intake_fee_lines RENAME TO billing_fee_lines;
ALTER TABLE public.billing_fee_lines RENAME COLUMN hcpcs TO code;
ALTER TABLE public.billing_fee_lines ALTER COLUMN charge_cents TYPE bigint;
ALTER TABLE public.billing_fee_lines
    ADD COLUMN version_id uuid,
    ADD COLUMN modifiers text[] NOT NULL DEFAULT '{}',
    ADD COLUMN allowed_cents bigint,
    ADD COLUMN rental_month_from integer,
    ADD COLUMN rental_month_to integer,
    ADD COLUMN starts_on date,
    ADD COLUMN ends_on date,
    ADD COLUMN position integer NOT NULL DEFAULT 0;
UPDATE public.billing_fee_lines
    SET starts_on = NULLIF(begins, '')::date, ends_on = NULLIF(ends, '')::date;

INSERT INTO public.billing_fee_schedules
    (id, tenant_id, name, payer_id, created_at, updated_at, source)
SELECT gen_random_uuid(), tenant_id,
       CASE WHEN payer_id = '' THEN 'Default' ELSE 'Payer ' || payer_id END,
       payer_id, now(), now(), 'intake'
FROM (SELECT DISTINCT tenant_id, payer_id FROM public.billing_fee_lines) AS named;

INSERT INTO public.billing_fee_versions
    (id, tenant_id, schedule_id, number, note, created_at, by_module)
SELECT gen_random_uuid(), tenant_id, id, 1, 'Moved from Intake', now(), 'intake'
FROM public.billing_fee_schedules;

UPDATE public.billing_fee_lines AS line SET version_id = version.id
FROM public.billing_fee_versions AS version
JOIN public.billing_fee_schedules AS schedule ON schedule.id = version.schedule_id
WHERE schedule.tenant_id = line.tenant_id AND schedule.payer_id = line.payer_id;

ALTER TABLE public.billing_fee_lines
    ALTER COLUMN version_id SET NOT NULL,
    ADD CONSTRAINT billing_fee_lines_version_fk
        FOREIGN KEY (version_id) REFERENCES public.billing_fee_versions (id),
    DROP COLUMN payer_id,
    DROP COLUMN begins,
    DROP COLUMN ends,
    ADD CONSTRAINT billing_fee_lines_code CHECK (code ~ '^[A-Z0-9][A-Z0-9.\\-]{0,19}$'),
    ADD CONSTRAINT billing_fee_lines_charge CHECK (charge_cents >= 0),
    ADD CONSTRAINT billing_fee_lines_allowed CHECK (allowed_cents IS NULL OR allowed_cents >= 0),
    ADD CONSTRAINT billing_fee_lines_units CHECK (max_units >= 0),
    ADD CONSTRAINT billing_fee_lines_modifiers CHECK (cardinality(modifiers) <= 4),
    ADD CONSTRAINT billing_fee_lines_months CHECK (
        (rental_month_from IS NULL OR rental_month_from BETWEEN 1 AND 99)
        AND (rental_month_to IS NULL OR rental_month_to BETWEEN 1 AND 99)
        AND (rental_month_from IS NULL OR rental_month_to IS NULL
             OR rental_month_from <= rental_month_to)
        AND (price_type = 'RENT' OR (rental_month_from IS NULL AND rental_month_to IS NULL))
    ),
    ADD CONSTRAINT billing_fee_lines_days
        CHECK (starts_on IS NULL OR ends_on IS NULL OR starts_on <= ends_on);
CREATE INDEX billing_fee_lines_version_idx
    ON public.billing_fee_lines (version_id, code, position);

CREATE TRIGGER billing_fee_versions_kept
    BEFORE UPDATE OR DELETE ON public.billing_fee_versions
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();
CREATE TRIGGER billing_fee_lines_kept
    BEFORE UPDATE OR DELETE ON public.billing_fee_lines
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();

CREATE TABLE public.billing_share_estimates (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    order_id uuid,
    policy_id uuid,
    eligibility_result_id uuid,
    payer_id text NOT NULL DEFAULT '',
    currency text NOT NULL DEFAULT 'USD'
        CONSTRAINT billing_share_estimates_currency CHECK (currency ~ '^[A-Z]{3}$'),
    allowed_cents bigint NOT NULL
        CONSTRAINT billing_share_estimates_allowed CHECK (allowed_cents >= 0),
    patient_cents bigint NOT NULL,
    payer_cents bigint NOT NULL,
    inputs jsonb NOT NULL,
    rule jsonb NOT NULL,
    steps jsonb NOT NULL,
    lines jsonb NOT NULL DEFAULT '[]',
    rule_set_id uuid,
    rule_version integer,
    created_at timestamptz NOT NULL,
    created_by uuid,
    by_module text NOT NULL DEFAULT '',
    CONSTRAINT billing_share_estimates_split CHECK (
        patient_cents >= 0 AND patient_cents <= allowed_cents
        AND payer_cents = allowed_cents - patient_cents
    )
);
CREATE INDEX billing_share_estimates_contact_idx
    ON public.billing_share_estimates (tenant_id, contact_id, created_at DESC);
CREATE TRIGGER billing_share_estimates_kept
    BEFORE UPDATE OR DELETE ON public.billing_share_estimates
    FOR EACH ROW EXECUTE FUNCTION public.billing_kept();
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
