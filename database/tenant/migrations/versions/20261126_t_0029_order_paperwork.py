"""An order's paperwork (wave 2, step 3).

`orders_paperwork` is new: one row per paper an order needs, for the whole order or one of
its items: its kind (a code of the `paperwork_kind` list, which orders owns), state (needed,
requested, received, valid, expired), purpose (initial, recertification, revision), who it
was asked of (a directory person, by id), how and when, how often it was asked again and
when to ask next, the document received (a documents id), the signed date, the first and
last day it is valid, the length of need in months, the paper it replaces and the one that
replaced it, the reason it was last rejected, when its expiry was raised, `source` and
`legacy_id`. No key points into another module's table; the order and its items are
orders' own and are named by id. Only one paper of a kind is current (not replaced) for the
order or for one item. What a paper says is sealed in the order's medical part, not here.

`orders_paperwork_history` is new: every change to a paper.
`orders_paperwork_settings` is new: per client, the papers an order needs per order type and
per item code, the window for a signed date (90 days before the order date unless the
client sets another), and how often and how far apart a paper is asked for again (2 and 3
days, as Intake's doctor reminders).

`workqueue_items` may now be raised by orders (`source` "orders"): a paper about to expire.

Revision ID: t_0029
Revises: t_0028
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0029"
down_revision: str | None = "t_0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATES = "('needed', 'requested', 'received', 'valid', 'expired')"

_SQL = f"""
CREATE TABLE public.orders_paperwork (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    item_id uuid,
    kind text NOT NULL CONSTRAINT orders_paperwork_kind CHECK (kind ~ '^[A-Z0-9][A-Z0-9_]{{0,19}}$'),
    state text NOT NULL CONSTRAINT orders_paperwork_state CHECK (state IN {_STATES}),
    purpose text NOT NULL CONSTRAINT orders_paperwork_purpose
        CHECK (purpose IN ('initial', 'recertification', 'revision')),
    requested_from uuid,
    requested_how text CONSTRAINT orders_paperwork_how
        CHECK (requested_how IN ('fax', 'portal', 'hand')),
    requested_at timestamptz,
    reask_count integer NOT NULL DEFAULT 0 CONSTRAINT orders_paperwork_reasks
        CHECK (reask_count >= 0),
    next_reask_on date,
    document_id uuid,
    received_at timestamptz,
    signed_on date,
    valid_from date,
    valid_until date,
    length_of_need_months integer CONSTRAINT orders_paperwork_length
        CHECK (length_of_need_months BETWEEN 1 AND 99),
    replaces_id uuid,
    replaced_by_id uuid,
    rejected_reason text NOT NULL DEFAULT '',
    warned_on date,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    updated_by uuid,
    source text NOT NULL
        CONSTRAINT orders_paperwork_source CHECK (source IN ('person', 'intake', 'orders', 'legacy')),
    legacy_id text,
    CONSTRAINT orders_paperwork_received CHECK (
        state IN ('needed', 'requested') OR document_id IS NOT NULL),
    CONSTRAINT orders_paperwork_signed CHECK (
        state NOT IN ('valid', 'expired') OR (signed_on IS NOT NULL AND valid_from IS NOT NULL)),
    CONSTRAINT orders_paperwork_dates CHECK (valid_until IS NULL OR valid_until >= valid_from)
);
CREATE UNIQUE INDEX orders_paperwork_current_idx ON public.orders_paperwork
    (tenant_id, order_id, kind, coalesce(item_id, '00000000-0000-0000-0000-000000000000'::uuid))
    WHERE replaced_by_id IS NULL;
CREATE INDEX orders_paperwork_order_idx ON public.orders_paperwork (tenant_id, order_id);
CREATE INDEX orders_paperwork_expiry_idx ON public.orders_paperwork (tenant_id, valid_until)
    WHERE state = 'valid' AND replaced_by_id IS NULL;
CREATE INDEX orders_paperwork_document_idx ON public.orders_paperwork (tenant_id, document_id)
    WHERE document_id IS NOT NULL;

CREATE TABLE public.orders_paperwork_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    paper_id uuid NOT NULL REFERENCES public.orders_paperwork (id),
    action text NOT NULL CONSTRAINT orders_paperwork_history_action CHECK (action IN
        ('added', 'requested', 'reasked', 'received', 'signed', 'rejected', 'expired',
         'recertified', 'replaced', 'warned')),
    from_state text CONSTRAINT orders_paperwork_history_from CHECK (from_state IN {_STATES}),
    to_state text NOT NULL CONSTRAINT orders_paperwork_history_to CHECK (to_state IN {_STATES}),
    at timestamptz NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    by_user uuid,
    by_module text NOT NULL DEFAULT '',
    note text NOT NULL DEFAULT ''
);
CREATE INDEX orders_paperwork_history_paper_idx
    ON public.orders_paperwork_history (tenant_id, paper_id, at, seq);

CREATE TABLE public.orders_paperwork_settings (
    tenant_id uuid PRIMARY KEY,
    by_type jsonb NOT NULL DEFAULT '{{}}'::jsonb,
    by_item jsonb NOT NULL DEFAULT '{{}}'::jsonb,
    signed_window_days integer NOT NULL DEFAULT 90
        CONSTRAINT orders_paperwork_settings_window CHECK (signed_window_days BETWEEN 0 AND 3650),
    reask_limit integer NOT NULL DEFAULT 2
        CONSTRAINT orders_paperwork_settings_reasks CHECK (reask_limit BETWEEN 0 AND 10),
    reask_days integer NOT NULL DEFAULT 3
        CONSTRAINT orders_paperwork_settings_days CHECK (reask_days BETWEEN 1 AND 30),
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

ALTER TABLE public.workqueue_items DROP CONSTRAINT workqueue_items_source;
ALTER TABLE public.workqueue_items ADD CONSTRAINT workqueue_items_source
    CHECK (source IN ('person', 'intake', 'orders', 'legacy'));
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
