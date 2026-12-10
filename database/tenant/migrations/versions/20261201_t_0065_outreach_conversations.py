"""Sam's conversations and strategy (campaigns Phases 4 and 5): what Sam made of each
reply, the draft answer it proposed, how far it may act on each kind of reply, threaded
follow-ups and the strategy behind an AI-assisted campaign.

New tables:
- `sales_reply_reviews`: one per reply Sam looked at with AI. Its kind (one of eleven),
  how sure it was, the lines it quoted as evidence (from the short preview Sam keeps), a
  return date for "out of office" and "not now", a referral (name and address the reply
  named), a draft answer from the Brain's facts, the autonomy level in force, its state
  (shadow, waiting for a person, needs a person, sent, done automatically, dismissed),
  what a person said it really was, and whether that agreed. No full message is kept.
- `sales_reply_autonomy`: per organization and reply kind, Shadow, Suggest or Automatic.
  No row means Shadow. Automatic is refused by the code for every kind except
  unsubscribe, out of office and wrong person.

Changed, additively:
- `sales_replies.header_id`: the reply's own `Message-ID`, so Sam's answer can name it in
  `In-Reply-To` and land in the same conversation.
- `sales_sends.rfc_id`: the `Message-ID` Sam put on a campaign's first email itself, so
  follow-ups can name it; empty for every other send.
- `sales_campaigns.thread_follow_ups` (default false): follow-ups go as replies under the
  first email ("Re: <first subject>"). Off for every existing campaign and, by default,
  for locked copy (content mode `exact`), so imported emails keep their own subjects;
  on by default only for a new AI-written or fill-in campaign. `sales_campaigns.strategy`: the AI-assisted plan behind the campaign
  (purpose, audience, value, sequence, success measure), empty for every other campaign.
- `sales_enrolments.replies_after`: replies up to this time are already dealt with (an
  "out of office" or "not now" a person or Sam paused the sequence for).
- `sales_handoffs.summary`: a short summary with evidence for the person taking over.

Organizations that never use campaigns have no rows in the new tables and send exactly as
before: replies are read with the same rules and every new column has a default that
changes nothing. Forward-only.

Revision ID: t_0065
Revises: t_0064
Create Date: 2026-12-01
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0065"
down_revision: str | None = "t_0064"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.sales_reply_reviews (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    reply_id uuid NOT NULL REFERENCES public.sales_replies (id) ON DELETE CASCADE,
    lead_id uuid NOT NULL REFERENCES public.sales_leads (id) ON DELETE CASCADE,
    campaign_id uuid REFERENCES public.sales_campaigns (id) ON DELETE SET NULL,
    enrolment_id uuid REFERENCES public.sales_enrolments (id) ON DELETE SET NULL,
    kind text NOT NULL CONSTRAINT sales_reply_reviews_kind CHECK (kind IN (
        'interested', 'question', 'referral', 'not_now', 'not_interested', 'unsubscribe',
        'out_of_office', 'wrong_person', 'bounce', 'complaint', 'other')),
    confidence real NOT NULL CONSTRAINT sales_reply_reviews_confidence
        CHECK (confidence >= 0 AND confidence <= 1),
    source text NOT NULL CONSTRAINT sales_reply_reviews_source
        CHECK (source IN ('ai', 'rules')),
    evidence jsonb NOT NULL DEFAULT '[]'::jsonb,
    summary text NOT NULL DEFAULT '',
    next_step text NOT NULL DEFAULT '',
    return_on date,
    referral_name text NOT NULL DEFAULT '',
    referral_email text NOT NULL DEFAULT '',
    topics jsonb NOT NULL DEFAULT '[]'::jsonb,
    draft_subject text NOT NULL DEFAULT '',
    draft_body text NOT NULL DEFAULT '',
    level text NOT NULL CONSTRAINT sales_reply_reviews_level
        CHECK (level IN ('shadow', 'suggest', 'automatic')),
    state text NOT NULL CONSTRAINT sales_reply_reviews_state CHECK (state IN (
        'shadow', 'waiting', 'needs_you', 'sent', 'done', 'dismissed')),
    why text NOT NULL DEFAULT '',
    person_kind text NOT NULL DEFAULT '',
    agreed boolean,
    decided_by uuid,
    decided_at timestamptz,
    send_id uuid REFERENCES public.sales_sends (id) ON DELETE SET NULL,
    referral_lead_id uuid REFERENCES public.sales_leads (id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE UNIQUE INDEX sales_reply_reviews_once ON public.sales_reply_reviews (tenant_id, reply_id);
CREATE INDEX sales_reply_reviews_open_idx
    ON public.sales_reply_reviews (tenant_id, state, created_at);
CREATE INDEX sales_reply_reviews_kind_idx
    ON public.sales_reply_reviews (tenant_id, kind, level);

CREATE TABLE public.sales_reply_autonomy (
    tenant_id uuid NOT NULL,
    kind text NOT NULL,
    level text NOT NULL CONSTRAINT sales_reply_autonomy_level
        CHECK (level IN ('shadow', 'suggest', 'automatic')),
    updated_by uuid,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, kind),
    CONSTRAINT sales_reply_autonomy_automatic
        CHECK (level <> 'automatic' OR kind IN ('unsubscribe', 'out_of_office', 'wrong_person'))
);

ALTER TABLE public.sales_replies ADD COLUMN header_id text NOT NULL DEFAULT '';
ALTER TABLE public.sales_sends ADD COLUMN rfc_id text NOT NULL DEFAULT '';
ALTER TABLE public.sales_campaigns ADD COLUMN thread_follow_ups boolean NOT NULL DEFAULT false;
ALTER TABLE public.sales_campaigns ADD COLUMN strategy jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE public.sales_enrolments ADD COLUMN replies_after timestamptz;
ALTER TABLE public.sales_handoffs ADD COLUMN summary text NOT NULL DEFAULT '';
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
