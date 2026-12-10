"""Sam's campaigns, Level 1 (Phases 1 and 2 of `AIDocs/04-Modules/outreach/campaigns-plan.md`).

New tables:
- `sales_campaigns`: one Campaign Plan: name, purpose, audience rule, mailbox, sending
  policy (JSON: new and total a day, sending days, days off, start and end, organization
  limit, lowest certainty), content mode, state, version, and whether a second person must
  approve.
- `sales_campaign_steps`: the emails of each campaign version in order, each naming one
  template version, with its wait (business or calendar days) after the previous send.
- `sales_template_versions`: immutable versions of campaign emails. Locked copy (the
  default) is sent byte-for-byte; an edit adds a version. `valid_until` holds a step whose
  copy has expired.
- `sales_enrolments`: one person in one campaign, its state, why it is held or stopped,
  the steps sent and when the next is due. One active campaign per person
  (`sales_enrolments_one_active`).
- `sales_campaign_approvals`: who approved which checkpoint (audience, message, schedule)
  for which version. An edit removes only the approvals it touched.

Changed, additively:
- `sales_sends` gains `campaign_id`, `enrolment_id` and `step`, empty for every send that
  is not a campaign's. `sales_sends_campaign_once` allows one real email per enrolment and
  step; the old `sales_sends_once` (tenant, lead, touch) stays as it is and keeps
  protecting every send.
- `sales_leads` gains `certainty` (verified, pattern, guess, unknown, or empty when the
  source gave none) and `backup_of` (the person this one is a backup for).

Organizations that never use campaigns have no rows here and send exactly as before.
No lead details are added beyond the certainty level. Forward-only.

Revision ID: t_0063
Revises: t_0062
Create Date: 2026-12-01
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0063"
down_revision: str | None = "t_0062"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.sales_leads ADD COLUMN certainty text NOT NULL DEFAULT ''
    CONSTRAINT sales_leads_certainty
    CHECK (certainty IN ('', 'verified', 'pattern', 'guess', 'unknown'));
ALTER TABLE public.sales_leads ADD COLUMN backup_of uuid
    REFERENCES public.sales_leads (id) ON DELETE SET NULL;

CREATE TABLE public.sales_template_versions (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    template_key uuid NOT NULL,
    version integer NOT NULL CONSTRAINT sales_template_versions_version CHECK (version >= 1),
    name text NOT NULL,
    subject text NOT NULL,
    body text NOT NULL,
    signature text NOT NULL DEFAULT '',
    locked boolean NOT NULL DEFAULT true,
    valid_until date,
    source_document text NOT NULL DEFAULT '',
    ai_written boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL,
    created_by uuid,
    CONSTRAINT sales_template_versions_once UNIQUE (tenant_id, template_key, version)
);

CREATE TABLE public.sales_campaigns (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL,
    purpose text NOT NULL CONSTRAINT sales_campaigns_purpose
        CHECK (purpose IN ('sales', 'partnership', 'recruiting', 'reengagement')),
    audience_rule text NOT NULL DEFAULT '',
    mailbox text NOT NULL DEFAULT '',
    policy jsonb NOT NULL,
    content_mode text NOT NULL DEFAULT 'exact' CONSTRAINT sales_campaigns_content_mode
        CHECK (content_mode IN ('exact', 'fill', 'ai_suggest', 'ai_write')),
    state text NOT NULL DEFAULT 'draft' CONSTRAINT sales_campaigns_state
        CHECK (state IN ('draft', 'approved', 'live', 'paused', 'completed')),
    version integer NOT NULL DEFAULT 1 CONSTRAINT sales_campaigns_version CHECK (version >= 1),
    second_approver_required boolean NOT NULL DEFAULT false,
    closure_wait integer NOT NULL DEFAULT 5
        CONSTRAINT sales_campaigns_closure CHECK (closure_wait >= 0),
    closure_unit text NOT NULL DEFAULT 'business' CONSTRAINT sales_campaigns_closure_unit
        CHECK (closure_unit IN ('business', 'calendar')),
    hold_reason text NOT NULL DEFAULT '',
    ai_written boolean NOT NULL DEFAULT false,
    apply_to text NOT NULL DEFAULT 'new_only' CONSTRAINT sales_campaigns_apply_to
        CHECK (apply_to IN ('new_only', 'remaining_steps')),
    created_by uuid,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    launched_at timestamptz
);
CREATE INDEX sales_campaigns_live_idx ON public.sales_campaigns (tenant_id)
    WHERE state = 'live';

CREATE TABLE public.sales_campaign_steps (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    campaign_id uuid NOT NULL REFERENCES public.sales_campaigns (id) ON DELETE CASCADE,
    campaign_version integer NOT NULL,
    position integer NOT NULL CONSTRAINT sales_campaign_steps_position CHECK (position >= 1),
    template_key uuid NOT NULL,
    template_version integer NOT NULL,
    delay integer NOT NULL DEFAULT 0 CONSTRAINT sales_campaign_steps_delay CHECK (delay >= 0),
    unit text NOT NULL DEFAULT 'business' CONSTRAINT sales_campaign_steps_unit
        CHECK (unit IN ('business', 'calendar')),
    CONSTRAINT sales_campaign_steps_once UNIQUE (campaign_id, campaign_version, position)
);

CREATE TABLE public.sales_enrolments (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    campaign_id uuid NOT NULL REFERENCES public.sales_campaigns (id) ON DELETE CASCADE,
    lead_id uuid NOT NULL REFERENCES public.sales_leads (id) ON DELETE CASCADE,
    state text NOT NULL CONSTRAINT sales_enrolments_state CHECK (state IN (
        'staged', 'eligible', 'held', 'approved', 'scheduled', 'in_sequence', 'replied',
        'completed_no_reply', 'stopped')),
    reason text NOT NULL DEFAULT '',
    rule text NOT NULL DEFAULT '',
    current_step integer NOT NULL DEFAULT 0
        CONSTRAINT sales_enrolments_step CHECK (current_step >= 0),
    next_due date,
    campaign_version integer NOT NULL,
    position integer NOT NULL DEFAULT 0,
    last_sent_at timestamptz,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT sales_enrolments_once UNIQUE (campaign_id, lead_id)
);
-- One active campaign per person.
CREATE UNIQUE INDEX sales_enrolments_one_active ON public.sales_enrolments (tenant_id, lead_id)
    WHERE state IN ('approved', 'scheduled', 'in_sequence');
CREATE INDEX sales_enrolments_campaign_idx
    ON public.sales_enrolments (campaign_id, state, position);
CREATE INDEX sales_enrolments_lead_idx ON public.sales_enrolments (tenant_id, lead_id);

CREATE TABLE public.sales_campaign_approvals (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    campaign_id uuid NOT NULL REFERENCES public.sales_campaigns (id) ON DELETE CASCADE,
    checkpoint text NOT NULL CONSTRAINT sales_campaign_approvals_checkpoint
        CHECK (checkpoint IN ('audience', 'message', 'schedule', 'launch')),
    approved_by uuid NOT NULL,
    approved_at timestamptz NOT NULL,
    campaign_version integer NOT NULL
);
CREATE INDEX sales_campaign_approvals_idx
    ON public.sales_campaign_approvals (campaign_id, campaign_version);

ALTER TABLE public.sales_sends ADD COLUMN campaign_id uuid
    REFERENCES public.sales_campaigns (id) ON DELETE SET NULL;
ALTER TABLE public.sales_sends ADD COLUMN enrolment_id uuid
    REFERENCES public.sales_enrolments (id) ON DELETE SET NULL;
ALTER TABLE public.sales_sends ADD COLUMN step integer
    CONSTRAINT sales_sends_step CHECK (step IS NULL OR step >= 1);
CREATE UNIQUE INDEX sales_sends_campaign_once
    ON public.sales_sends (tenant_id, enrolment_id, step)
    WHERE is_test = false AND status <> 'failed' AND enrolment_id IS NOT NULL;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
