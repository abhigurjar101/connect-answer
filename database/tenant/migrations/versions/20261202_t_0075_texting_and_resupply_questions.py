"""Texting parity and resupply completion.

Messaging:

- `messaging_messages` gains what a question needs: `asks` (what a message out asks, in
  the sending module's words; empty for none), `reply_until`, `answered_by` (the one reply
  that answered it), and for a reply `answer_of` and `routed_to` (the module it was passed
  to). A partial index finds the question still waiting at a number.
- `messaging_settings` gains `keyword_replies` (answer STOP, START and HELP in the
  client's own words; off by default, as the text provider answers them).
- `messaging_broadcasts` is new: one text to a chosen list of contacts, a draft until a
  second person approves it; the database refuses the writer or last editor approving it.
- `messaging_document_links` is new: a document sent by text as a signed, expiring link,
  with who sent it, how often it was opened and whether it was taken back.

Resupply:

- `resupply_program_items` gains `bundle`: items of one program with the same bundle name
  share one date (the latest of their dates), such as a humidifier and its water chamber.
- `resupply_question_sets` is new: the questions asked before a resupply ships, for a
  program's items (or all) and a payer (or every payer), versioned by `updated_at`.
- `resupply_answers` is new: each answer to a question on a cycle, sealed, with how it
  came (a staff member, or the contact's text reply) and what it did to the order. One
  answer per question per cycle; a later answer replaces it.
- `resupply_cycles` gains `review_reason`: an answer that asks a person to look holds the
  order until a person releases it.

Forward-only.

Revision ID: t_0075
Revises: t_0074
Create Date: 2026-12-02
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0075"
down_revision: str | None = "t_0074"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MESSAGING = """
ALTER TABLE public.messaging_messages
    ADD COLUMN asks text NOT NULL DEFAULT '',
    ADD COLUMN reply_until timestamptz,
    ADD COLUMN answered_by uuid,
    ADD COLUMN answer_of uuid,
    ADD COLUMN routed_to text NOT NULL DEFAULT '';
ALTER TABLE public.messaging_messages
    ADD CONSTRAINT messaging_messages_asks_out CHECK (asks = '' OR direction = 'out'),
    ADD CONSTRAINT messaging_messages_answer_in CHECK (answer_of IS NULL OR direction = 'in');
CREATE INDEX messaging_messages_question_idx
    ON public.messaging_messages (tenant_id, address_hash, created_at DESC)
    WHERE asks <> '' AND answered_by IS NULL;

ALTER TABLE public.messaging_settings
    ADD COLUMN keyword_replies boolean NOT NULL DEFAULT false;

CREATE TABLE public.messaging_broadcasts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL CONSTRAINT messaging_broadcasts_name CHECK (length(name) BETWEEN 1 AND 120),
    body text NOT NULL CONSTRAINT messaging_broadcasts_body CHECK (length(body) BETWEEN 1 AND 1600),
    purpose text NOT NULL CONSTRAINT messaging_broadcasts_purpose
        CHECK (purpose IN ('care', 'marketing')),
    contact_ids uuid[] NOT NULL CONSTRAINT messaging_broadcasts_contacts
        CHECK (cardinality(contact_ids) BETWEEN 1 AND 1000),
    status text NOT NULL CONSTRAINT messaging_broadcasts_status
        CHECK (status IN ('draft', 'approved', 'cancelled')),
    created_at timestamptz NOT NULL,
    created_by uuid NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    approved_at timestamptz,
    approved_by uuid,
    cancelled_at timestamptz,
    cancelled_by uuid,
    cancel_reason text NOT NULL DEFAULT '',
    CONSTRAINT messaging_broadcasts_approval
        CHECK ((approved_at IS NULL) = (approved_by IS NULL)),
    CONSTRAINT messaging_broadcasts_second_person CHECK (
        approved_by IS NULL
        OR (approved_by <> created_by AND approved_by IS DISTINCT FROM updated_by)
    ),
    CONSTRAINT messaging_broadcasts_cancelled
        CHECK ((status = 'cancelled') = (cancelled_at IS NOT NULL))
);
CREATE INDEX messaging_broadcasts_list_idx
    ON public.messaging_broadcasts (tenant_id, created_at DESC);

CREATE TABLE public.messaging_document_links (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    document_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    message_id uuid,
    created_at timestamptz NOT NULL,
    created_by uuid NOT NULL,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    revoked_by uuid,
    opened integer NOT NULL DEFAULT 0 CONSTRAINT messaging_document_links_opened
        CHECK (opened >= 0),
    last_opened_at timestamptz,
    CONSTRAINT messaging_document_links_ends CHECK (expires_at > created_at),
    CONSTRAINT messaging_document_links_revoked
        CHECK ((revoked_at IS NULL) = (revoked_by IS NULL))
);
CREATE INDEX messaging_document_links_contact_idx
    ON public.messaging_document_links (tenant_id, contact_id, created_at DESC);
CREATE INDEX messaging_document_links_document_idx
    ON public.messaging_document_links (tenant_id, document_id, created_at DESC);
"""

_RESUPPLY = """
ALTER TABLE public.resupply_program_items
    ADD COLUMN bundle text NOT NULL DEFAULT ''
        CONSTRAINT resupply_program_items_bundle CHECK (length(bundle) <= 40);

ALTER TABLE public.resupply_cycles
    ADD COLUMN review_reason text NOT NULL DEFAULT '';

CREATE TABLE public.resupply_question_sets (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL CONSTRAINT resupply_question_sets_name
        CHECK (length(name) BETWEEN 1 AND 120),
    codes text[] NOT NULL DEFAULT '{}',
    payer_id text NOT NULL DEFAULT '',
    questions jsonb NOT NULL CONSTRAINT resupply_question_sets_questions
        CHECK (jsonb_typeof(questions) = 'array' AND jsonb_array_length(questions) BETWEEN 1 AND 20),
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    created_by uuid,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);
CREATE INDEX resupply_question_sets_tenant_idx
    ON public.resupply_question_sets (tenant_id, name);

CREATE TABLE public.resupply_answers (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    cycle_id uuid NOT NULL REFERENCES public.resupply_cycles (id),
    question_set_id uuid NOT NULL REFERENCES public.resupply_question_sets (id),
    question_key text NOT NULL,
    question text NOT NULL,
    answer_sealed bytea NOT NULL,
    effect text NOT NULL CONSTRAINT resupply_answers_effect
        CHECK (effect IN ('none', 'skip_item', 'needs_person')),
    item_code text NOT NULL DEFAULT '',
    answered_by text NOT NULL CONSTRAINT resupply_answers_by
        CHECK (answered_by IN ('person', 'contact')),
    by_user uuid,
    reference text NOT NULL DEFAULT '',
    answered_at timestamptz NOT NULL,
    CONSTRAINT resupply_answers_one UNIQUE (cycle_id, question_set_id, question_key),
    CONSTRAINT resupply_answers_staff_named
        CHECK (answered_by <> 'person' OR by_user IS NOT NULL)
);
CREATE INDEX resupply_answers_cycle_idx ON public.resupply_answers (tenant_id, cycle_id);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_MESSAGING + _RESUPPLY)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
