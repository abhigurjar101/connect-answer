"""Sam at scale (campaigns Phase 6, Level 3): several mailboxes, deliverability, booking
events and experiments.

New tables:
- `sales_extra_mailboxes`: more connected mailboxes besides the organization's first one
  (`sales_mailboxes`, unchanged). Each is Google or Microsoft, with its own From name,
  signature and daily limit. The client secret and refresh token are encrypted, as for
  the first mailbox. A campaign names one in `sales_campaigns.mailbox` (its id); empty is
  the first mailbox, as before.
- `sales_mailbox_health`: a mailbox whose campaigns Sam paused because too many emails
  bounced or people complained, with the reason, and when a person cleared it. The key
  is `default` for the first mailbox, else the extra mailbox's id.
- `sales_domain_auth`: the SPF, DKIM and DMARC answer for a sending domain, kept for a day.
- `sales_sending_rules`: per organization, the auto-pause thresholds (bounce rate, its
  minimum sample, complaint rate) and an experiment's minimum sample. No row means the
  defaults (5 %, 40 sends, 0.3 %, 100 sends).
- `sales_booking_hooks`: that a booking webhook is set up and when its secret was made.
  The secret itself is only in the secret store, never here.
- `sales_meetings`: confirmed meetings, from a booking tool's webhook or marked by a
  person. One per booking tool event id, so a replayed webhook changes nothing.
- `sales_step_variants`: an optional variant B (subject or opening) of one campaign step,
  pointing at its own approved template version.

Changed, additively:
- `sales_sends.mailbox_id`: which extra mailbox sent it; null for the first mailbox, so
  every existing send counts against the first mailbox's limit as before.
  `sales_sends.variant`: 'A' or 'B' for a step with an experiment, else empty.
- `sales_replies.mailbox_id`: the extra mailbox a reply was read from; null otherwise.

Organizations that never add a mailbox, a webhook or a variant have no rows in the new
tables and send exactly as before. Forward-only.

Revision ID: t_0066
Revises: t_0065
Create Date: 2026-12-02
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0066"
down_revision: str | None = "t_0065"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.sales_extra_mailboxes (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    label text NOT NULL DEFAULT '',
    from_name text NOT NULL DEFAULT '',
    signature text NOT NULL DEFAULT '',
    daily_cap integer NOT NULL CONSTRAINT sales_extra_mailboxes_cap
        CHECK (daily_cap >= 1 AND daily_cap <= 2000),
    client_id text NOT NULL DEFAULT '',
    client_secret_sealed text NOT NULL DEFAULT '',
    refresh_token_sealed text NOT NULL DEFAULT '',
    address text NOT NULL DEFAULT '',
    state text NOT NULL CONSTRAINT sales_extra_mailboxes_state CHECK (state IN (
        'new', 'app_saved', 'connected', 'needs_reconnect', 'needs_it_setup')),
    pending_hash text NOT NULL DEFAULT '',
    pending_expires timestamptz,
    connected_at timestamptz,
    can_read boolean NOT NULL DEFAULT false,
    replies_checked_at timestamptz,
    provider text NOT NULL DEFAULT 'google'
        CONSTRAINT sales_extra_mailboxes_provider CHECK (provider IN ('google', 'microsoft')),
    mailbox_type text NOT NULL DEFAULT 'own'
        CONSTRAINT sales_extra_mailboxes_type CHECK (mailbox_type IN ('own', 'shared')),
    connected_user text NOT NULL DEFAULT '',
    personal boolean NOT NULL DEFAULT false,
    wants_read boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE INDEX sales_extra_mailboxes_tenant_idx
    ON public.sales_extra_mailboxes (tenant_id, created_at);

CREATE TABLE public.sales_mailbox_health (
    tenant_id uuid NOT NULL,
    mailbox_key text NOT NULL,
    paused_at timestamptz,
    reason text NOT NULL DEFAULT '',
    cleared_at timestamptz,
    cleared_by uuid,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, mailbox_key)
);

CREATE TABLE public.sales_domain_auth (
    tenant_id uuid NOT NULL,
    domain text NOT NULL,
    checked_on date NOT NULL,
    spf boolean,
    dkim boolean,
    dmarc boolean,
    dmarc_policy text NOT NULL DEFAULT '',
    PRIMARY KEY (tenant_id, domain, checked_on)
);

CREATE TABLE public.sales_sending_rules (
    tenant_id uuid PRIMARY KEY,
    bounce_rate real NOT NULL DEFAULT 0.05 CONSTRAINT sales_sending_rules_bounce
        CHECK (bounce_rate > 0 AND bounce_rate <= 1),
    bounce_min_sends integer NOT NULL DEFAULT 40 CONSTRAINT sales_sending_rules_min
        CHECK (bounce_min_sends >= 1),
    complaint_rate real NOT NULL DEFAULT 0.003 CONSTRAINT sales_sending_rules_complaint
        CHECK (complaint_rate > 0 AND complaint_rate <= 1),
    experiment_min_sends integer NOT NULL DEFAULT 100 CONSTRAINT sales_sending_rules_experiment
        CHECK (experiment_min_sends >= 1),
    updated_by uuid,
    updated_at timestamptz NOT NULL
);

CREATE TABLE public.sales_booking_hooks (
    tenant_id uuid PRIMARY KEY,
    created_at timestamptz NOT NULL,
    rotated_at timestamptz NOT NULL,
    rotated_by uuid
);

CREATE TABLE public.sales_meetings (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    lead_id uuid NOT NULL REFERENCES public.sales_leads (id) ON DELETE CASCADE,
    source text NOT NULL CONSTRAINT sales_meetings_source CHECK (source IN ('webhook', 'manual')),
    event_id text NOT NULL DEFAULT '',
    starts_at timestamptz,
    created_by uuid,
    created_at timestamptz NOT NULL
);
CREATE UNIQUE INDEX sales_meetings_event_once
    ON public.sales_meetings (tenant_id, event_id) WHERE event_id <> '';
CREATE INDEX sales_meetings_lead_idx ON public.sales_meetings (tenant_id, lead_id);

CREATE TABLE public.sales_step_variants (
    tenant_id uuid NOT NULL,
    campaign_id uuid NOT NULL REFERENCES public.sales_campaigns (id) ON DELETE CASCADE,
    campaign_version integer NOT NULL,
    position integer NOT NULL,
    kind text NOT NULL CONSTRAINT sales_step_variants_kind CHECK (kind IN ('subject', 'opening')),
    template_key uuid NOT NULL,
    template_version integer NOT NULL,
    created_by uuid,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (campaign_id, campaign_version, position)
);

ALTER TABLE public.sales_sends ADD COLUMN mailbox_id uuid;
ALTER TABLE public.sales_sends ADD COLUMN variant text NOT NULL DEFAULT ''
    CONSTRAINT sales_sends_variant CHECK (variant IN ('', 'A', 'B'));
CREATE INDEX sales_sends_mailbox_idx ON public.sales_sends (tenant_id, mailbox_id, created_at);
ALTER TABLE public.sales_replies ADD COLUMN mailbox_id uuid;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
