"""Integrations (wave 7, step 1): partner feeds.

New tables, named for the module:

- `integrations_connections`: an outside system a client exchanges records with. Settings
  are plain values, never a secret; a secret is the name of a secret-store entry.
- `integrations_field_maps`: which field of a message goes to which record field, per
  connection and message kind, versioned and only ever added.
- `integrations_inbound`: messages received, once per connection and external id, with a
  sealed payload and a status from received to applied, a person's, or rejected.
- `integrations_outbound`: messages to send, once per connection and external id, with a
  sealed payload, tries and the outside system's answer.
- `integrations_history`: every status move of a message, only ever added.
- `integrations_links`: the records a connection's messages made or matched, by the
  outside system's own id, so a second message finds the same person or order.

`workqueue_items` may now be raised by integrations. Forward-only.

Revision ID: t_0043
Revises: t_0042
Create Date: 2026-11-28
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0043"
down_revision: str | None = "t_0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.integrations_connections (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL CONSTRAINT integrations_connections_name CHECK (name <> ''),
    kind text NOT NULL CONSTRAINT integrations_connections_kind
        CHECK (kind IN ('health_system', 'partner_portal', 'lab', 'other')),
    direction text NOT NULL CONSTRAINT integrations_connections_direction
        CHECK (direction IN ('in', 'out', 'both')),
    active boolean NOT NULL DEFAULT false,
    adapter text NOT NULL,
    settings jsonb NOT NULL DEFAULT '{}',
    secret_ref text NOT NULL DEFAULT ''
        CONSTRAINT integrations_connections_secret_ref
        CHECK (secret_ref = '' OR secret_ref ~ '^[a-z0-9][a-z0-9-]{2,126}$'),
    subscriptions jsonb NOT NULL DEFAULT '[]',
    match_on jsonb NOT NULL DEFAULT '[]',
    cursor text NOT NULL DEFAULT '',
    received_at timestamptz,
    last_error text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    updated_by uuid,
    source text NOT NULL DEFAULT 'person'
        CONSTRAINT integrations_connections_source CHECK (source IN ('person', 'legacy')),
    legacy_id text
);
CREATE UNIQUE INDEX integrations_connections_one_name
    ON public.integrations_connections (tenant_id, lower(name));

CREATE TABLE public.integrations_field_maps (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    connection_id uuid NOT NULL REFERENCES public.integrations_connections (id),
    kind text NOT NULL,
    version integer NOT NULL CONSTRAINT integrations_field_maps_version CHECK (version > 0),
    rules jsonb NOT NULL,
    note text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    created_by uuid,
    CONSTRAINT integrations_field_maps_unique UNIQUE (connection_id, kind, version)
);

CREATE TABLE public.integrations_inbound (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    connection_id uuid NOT NULL REFERENCES public.integrations_connections (id),
    kind text NOT NULL,
    external_id text NOT NULL,
    payload_sealed bytea NOT NULL,
    status text NOT NULL CONSTRAINT integrations_inbound_status
        CHECK (status IN ('received', 'mapped', 'applied', 'needs_person', 'rejected')),
    status_reason text NOT NULL DEFAULT '',
    map_version integer NOT NULL DEFAULT 0,
    records jsonb NOT NULL DEFAULT '{}',
    resolved_contact_id uuid,
    create_contact boolean NOT NULL DEFAULT false,
    work_item_id uuid,
    attempts integer NOT NULL DEFAULT 0,
    sent_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT integrations_inbound_once UNIQUE (connection_id, external_id)
);
CREATE INDEX integrations_inbound_list_idx
    ON public.integrations_inbound (tenant_id, received_at DESC);
CREATE INDEX integrations_inbound_work_idx
    ON public.integrations_inbound (tenant_id, received_at)
    WHERE status IN ('received', 'mapped');

CREATE TABLE public.integrations_outbound (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    connection_id uuid NOT NULL REFERENCES public.integrations_connections (id),
    kind text NOT NULL,
    external_id text NOT NULL,
    payload_sealed bytea NOT NULL,
    status text NOT NULL CONSTRAINT integrations_outbound_status
        CHECK (status IN ('queued', 'sent', 'failed')),
    status_reason text NOT NULL DEFAULT '',
    record_type text NOT NULL DEFAULT '',
    record_id uuid,
    attempts integer NOT NULL DEFAULT 0,
    next_attempt_at timestamptz NOT NULL,
    last_attempt_at timestamptz,
    last_error text NOT NULL DEFAULT '',
    partner_reference text NOT NULL DEFAULT '',
    sent_at timestamptz,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT integrations_outbound_once UNIQUE (connection_id, external_id)
);
CREATE INDEX integrations_outbound_list_idx
    ON public.integrations_outbound (tenant_id, created_at DESC);
CREATE INDEX integrations_outbound_due_idx
    ON public.integrations_outbound (tenant_id, next_attempt_at)
    WHERE status = 'queued';

CREATE TABLE public.integrations_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    message_id uuid NOT NULL,
    direction text NOT NULL CONSTRAINT integrations_history_direction
        CHECK (direction IN ('in', 'out')),
    seq bigint GENERATED ALWAYS AS IDENTITY,
    from_status text,
    to_status text NOT NULL,
    at timestamptz NOT NULL,
    origin text NOT NULL CONSTRAINT integrations_history_origin
        CHECK (origin IN ('person', 'system')),
    by_user uuid,
    reason text NOT NULL DEFAULT ''
);
CREATE INDEX integrations_history_message_idx
    ON public.integrations_history (tenant_id, message_id, at, seq);

CREATE TABLE public.integrations_links (
    tenant_id uuid NOT NULL,
    connection_id uuid NOT NULL REFERENCES public.integrations_connections (id),
    kind text NOT NULL CONSTRAINT integrations_links_kind
        CHECK (kind IN ('contact', 'order', 'document', 'policy')),
    external_id text NOT NULL,
    record_id uuid NOT NULL,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (connection_id, kind, external_id)
);
CREATE INDEX integrations_links_record_idx
    ON public.integrations_links (tenant_id, kind, record_id);

ALTER TABLE public.workqueue_items DROP CONSTRAINT workqueue_items_source;
ALTER TABLE public.workqueue_items ADD CONSTRAINT workqueue_items_source
    CHECK (source IN ('person', 'intake', 'orders', 'scheduling', 'inventory', 'billing',
                      'resupply', 'compliance', 'crm', 'payables', 'integrations', 'legacy'));
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
