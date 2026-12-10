"""A person's policies, eligibility results and authorizations move to `coverage` (wave 1,
step 6).

`intake_authorizations` becomes `coverage_authorizations` and `intake_authorization_log`
becomes `coverage_authorization_log`, with their keys, checks and indexes renamed. Both
gain `source` (every row so far was written by the Intake employee) and `legacy_id`. The
asking work item (`case_id`, Intake's case) may now be empty, for an authorization a person
adds on coverage's own routes. The foreign keys from both tables to `intake_cases` are
dropped, as no module's table points into another's; the keys inside coverage (a log line
to its authorization, an authorization to the one it answers) stay. The sealed values stay
bound to the old table names, so rows written before the move open unchanged.

New: `coverage_authorization_lines`, the units of each billing code an authorization
approves, uses and has left; `coverage_policies`, a person's policies, with the member id,
group, plan, subscriber and benefit figures sealed and a fingerprint of the member id; and
`coverage_eligibility_results`, the stored result of each eligibility check, with the
payer's whole answer sealed. A policy keeps the contact's id and a result the contact's
and the asking record's ids, without foreign keys; an Intake case gains
`eligibility_result_id`, the result it uses. Policies Intake kept inside the patient record,
and the coverage it kept on its cases, are sealed there, so the code moves them on the
record's next save; no data is copied here.

The policy and eligibility lists now belong to coverage, so a client's saved values for
them move from the owner "intake" to "coverage" in `reference_lists`. The tables are
renamed, not copied: only development data exists.

Revision ID: t_0023
Revises: t_0022
Create Date: 2026-11-27
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0023"
down_revision: str | None = "t_0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MOVED_LISTS = (
    "benefit_type",
    "coverage_level",
    "eligibility_method",
    "eligibility_status",
    "insurance_plan",
    "insurance_status",
    "insurance_type",
    "plan_network",
    "service_type",
    "subscriber_relationship",
)

_AUTHORIZATIONS = """
ALTER TABLE public.intake_authorization_log DROP CONSTRAINT IF EXISTS intake_authorization_log_case_fk;
ALTER TABLE public.intake_authorizations DROP CONSTRAINT IF EXISTS intake_authorizations_case_fk;

ALTER TABLE public.intake_authorizations RENAME TO coverage_authorizations;
ALTER TABLE public.coverage_authorizations
    RENAME CONSTRAINT intake_authorizations_pkey TO coverage_authorizations_pkey;
ALTER TABLE public.coverage_authorizations
    RENAME CONSTRAINT intake_authorizations_kind TO coverage_authorizations_kind;
ALTER TABLE public.coverage_authorizations
    RENAME CONSTRAINT intake_authorizations_channel TO coverage_authorizations_channel;
ALTER TABLE public.coverage_authorizations
    RENAME CONSTRAINT intake_authorizations_status TO coverage_authorizations_status;
ALTER TABLE public.coverage_authorizations
    RENAME CONSTRAINT intake_authorizations_units TO coverage_authorizations_units;
ALTER TABLE public.coverage_authorizations
    RENAME CONSTRAINT intake_authorizations_linked_to_fkey TO coverage_authorizations_linked_to_fkey;
ALTER INDEX public.intake_authorizations_case_idx RENAME TO coverage_authorizations_case_idx;
ALTER INDEX public.intake_authorizations_approved_idx
    RENAME TO coverage_authorizations_approved_idx;
ALTER TABLE public.coverage_authorizations
    ALTER COLUMN case_id DROP NOT NULL,
    ADD COLUMN source text NOT NULL DEFAULT 'intake'
        CONSTRAINT coverage_authorizations_source CHECK (source IN ('person', 'intake', 'legacy')),
    ADD COLUMN legacy_id text;
CREATE INDEX coverage_authorizations_order_idx
    ON public.coverage_authorizations (tenant_id, order_id, created_at DESC);

ALTER TABLE public.intake_authorization_log RENAME TO coverage_authorization_log;
ALTER TABLE public.coverage_authorization_log
    RENAME CONSTRAINT intake_authorization_log_pkey TO coverage_authorization_log_pkey;
ALTER TABLE public.coverage_authorization_log
    RENAME CONSTRAINT intake_authorization_log_channel TO coverage_authorization_log_channel;
ALTER TABLE public.coverage_authorization_log
    RENAME CONSTRAINT intake_authorization_log_action TO coverage_authorization_log_action;
ALTER TABLE public.coverage_authorization_log
    RENAME CONSTRAINT intake_authorization_log_authorization_id_fkey
    TO coverage_authorization_log_authorization_id_fkey;
ALTER INDEX public.intake_authorization_log_case_idx RENAME TO coverage_authorization_log_case_idx;
ALTER TABLE public.coverage_authorization_log
    ALTER COLUMN case_id DROP NOT NULL,
    ADD COLUMN source text NOT NULL DEFAULT 'intake'
        CONSTRAINT coverage_authorization_log_source
        CHECK (source IN ('person', 'intake', 'legacy')),
    ADD COLUMN legacy_id text;
UPDATE public.coverage_authorization_log SET source = 'person' WHERE by_user IS NOT NULL;
CREATE INDEX coverage_authorization_log_authorization_idx
    ON public.coverage_authorization_log (tenant_id, authorization_id, at);

CREATE TABLE public.coverage_authorization_lines (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    authorization_id uuid NOT NULL REFERENCES public.coverage_authorizations (id),
    hcpcs text NOT NULL,
    units_approved integer
        CONSTRAINT coverage_authorization_lines_approved CHECK (units_approved >= 0),
    units_used integer NOT NULL DEFAULT 0
        CONSTRAINT coverage_authorization_lines_used CHECK (units_used >= 0),
    carried_from uuid REFERENCES public.coverage_authorization_lines (id),
    source text NOT NULL DEFAULT 'person'
        CONSTRAINT coverage_authorization_lines_source
        CHECK (source IN ('person', 'intake', 'legacy')),
    legacy_id text,
    CONSTRAINT coverage_authorization_lines_code UNIQUE (authorization_id, hcpcs)
);
CREATE INDEX coverage_authorization_lines_tenant_idx
    ON public.coverage_authorization_lines (tenant_id, authorization_id);
"""

_POLICIES = """
CREATE TABLE public.coverage_policies (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    level text NOT NULL CONSTRAINT coverage_policies_not_self_pay CHECK (level <> 'SP'),
    payer_id text NOT NULL DEFAULT '',
    relationship text NOT NULL DEFAULT 'S',
    subscriber_contact_id uuid,
    starts text NOT NULL DEFAULT '',
    ends text NOT NULL DEFAULT '',
    active boolean NOT NULL DEFAULT true,
    member_hash bytea,
    details_sealed bytea NOT NULL,
    source text NOT NULL
        CONSTRAINT coverage_policies_source CHECK (source IN ('person', 'intake', 'legacy')),
    legacy_id text,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    updated_by uuid,
    CONSTRAINT coverage_policies_dates CHECK (starts = '' OR ends = '' OR ends >= starts)
);
CREATE INDEX coverage_policies_contact_idx ON public.coverage_policies (tenant_id, contact_id);
CREATE INDEX coverage_policies_member_idx ON public.coverage_policies (tenant_id, member_hash);

CREATE TABLE public.coverage_eligibility_results (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    payer_id text NOT NULL DEFAULT '',
    checked_at timestamptz NOT NULL,
    source text NOT NULL CONSTRAINT coverage_eligibility_results_source
        CHECK (source IN ('payer', 'phone', 'legacy')),
    status text NOT NULL CONSTRAINT coverage_eligibility_results_status
        CHECK (status IN ('active', 'inactive')),
    contact_id uuid,
    policy_id uuid REFERENCES public.coverage_policies (id),
    asked_for_type text NOT NULL DEFAULT '',
    asked_for_id uuid,
    covered boolean,
    in_network boolean,
    copay_cents integer,
    coinsurance_percent double precision,
    deductible_remaining_cents integer,
    out_of_pocket_remaining_cents integer,
    plan_name text NOT NULL DEFAULT '',
    reference text NOT NULL DEFAULT '',
    call_reference text NOT NULL DEFAULT '',
    call_date text NOT NULL DEFAULT '',
    recorded_by uuid,
    recorded_at timestamptz,
    details_sealed bytea,
    voided boolean NOT NULL DEFAULT false,
    legacy_id text
);
CREATE INDEX coverage_eligibility_results_contact_idx
    ON public.coverage_eligibility_results (tenant_id, contact_id, checked_at DESC);
CREATE INDEX coverage_eligibility_results_policy_idx
    ON public.coverage_eligibility_results (tenant_id, policy_id, checked_at DESC);
CREATE INDEX coverage_eligibility_results_asked_idx
    ON public.coverage_eligibility_results (tenant_id, asked_for_id);
"""

# An Intake case points at the eligibility result it uses, without a foreign key.
_CASES = """
ALTER TABLE public.intake_cases ADD COLUMN eligibility_result_id uuid;
"""

_LISTS = f"""
UPDATE public.reference_lists SET owner = 'coverage'
    WHERE owner = 'intake' AND key IN ({", ".join(f"'{key}'" for key in _MOVED_LISTS)});
"""

_SQL = _AUTHORIZATIONS + _POLICIES + _CASES + _LISTS


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
