"""The shared secure links and the patient portal.

In each organization's own database (the database is the boundary; no row-level security):

- `secure_links`: a signed, expiring, single-purpose link to one contact's task, for any
  module. Only the SHA-256 of its token is kept. Never deleted: a link stops by its time,
  by its use (when it is for one use) or by a person withdrawing it.
- `portal_settings`: one row per organization: whether every patient may sign in unless
  switched off, and the document kinds patients see.
- `portal_access`: a person's choice for one patient (on or off). No row: the setting
  decides.
- `portal_accounts`: a phone or email that signed in, as a keyed fingerprint only. Not a
  person of the organization: no `app_user`, no role, no permission.
- `portal_challenges`: one code sent (its hash), the patients it may sign in as, tries.
- `portal_sessions`: a signed-in session (its token's hash), the patients it may act for
  and the one chosen; 30 minutes idle, 12 hours at most.
- `portal_sign_in_events`: what happened at each try, by fingerprints only, for the rate
  limits and lockout.
- `portal_change_requests`: a patient's request to change their details or insurance,
  sealed, decided by a person.
- `workqueue_items.source`: 'portal' for the "Needs you" item a request raises.

Forward-only.

Revision ID: t_0074
Revises: t_0073
Create Date: 2026-12-02
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0074"
down_revision: str | None = "t_0073"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.secure_links (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    purpose text NOT NULL CONSTRAINT secure_links_purpose
        CHECK (purpose ~ '^[a-z][a-z0-9_]{1,30}\\.[a-z][a-z0-9_]{1,30}$'),
    contact_id uuid NOT NULL,
    record_type text NOT NULL CONSTRAINT secure_links_record_type
        CHECK (record_type ~ '^[a-z][a-z0-9_]{1,39}$'),
    record_id uuid NOT NULL,
    token_hash bytea NOT NULL CONSTRAINT secure_links_token_hash
        CHECK (length(token_hash) = 32),
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    single_use boolean NOT NULL DEFAULT true,
    created_by uuid,
    created_by_module text NOT NULL DEFAULT '',
    opened_at timestamptz,
    open_count integer NOT NULL DEFAULT 0 CONSTRAINT secure_links_open_count
        CHECK (open_count >= 0),
    used_at timestamptz,
    withdrawn_at timestamptz,
    withdrawn_by uuid,
    CONSTRAINT secure_links_expiry CHECK (expires_at > created_at)
);
CREATE UNIQUE INDEX secure_links_token_unique ON public.secure_links (token_hash);
CREATE INDEX secure_links_contact_idx
    ON public.secure_links (tenant_id, contact_id, created_at DESC);

CREATE TABLE public.portal_settings (
    tenant_id uuid PRIMARY KEY,
    everyone boolean NOT NULL DEFAULT false,
    document_kinds text[] NOT NULL DEFAULT '{}',
    updated_at timestamptz,
    updated_by uuid
);

CREATE TABLE public.portal_access (
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    enabled boolean NOT NULL,
    changed_at timestamptz NOT NULL,
    changed_by uuid,
    PRIMARY KEY (tenant_id, contact_id)
);

CREATE TABLE public.portal_accounts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    address_kind text NOT NULL CONSTRAINT portal_accounts_kind
        CHECK (address_kind IN ('text', 'email')),
    address_lookup bytea NOT NULL,
    created_at timestamptz NOT NULL,
    last_sign_in_at timestamptz NOT NULL
);
CREATE UNIQUE INDEX portal_accounts_address_unique
    ON public.portal_accounts (tenant_id, address_kind, address_lookup);

CREATE TABLE public.portal_challenges (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    address_kind text NOT NULL CONSTRAINT portal_challenges_kind
        CHECK (address_kind IN ('text', 'email')),
    address_lookup bytea NOT NULL,
    code_hash bytea NOT NULL,
    contact_ids uuid[] NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    sent_at timestamptz NOT NULL,
    send_count integer NOT NULL DEFAULT 1 CONSTRAINT portal_challenges_send_count
        CHECK (send_count >= 1),
    tries integer NOT NULL DEFAULT 0 CONSTRAINT portal_challenges_tries CHECK (tries >= 0),
    used_at timestamptz,
    link_id uuid REFERENCES public.secure_links (id)
);
CREATE INDEX portal_challenges_created_idx ON public.portal_challenges (tenant_id, created_at);

CREATE TABLE public.portal_sessions (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    account_id uuid NOT NULL REFERENCES public.portal_accounts (id),
    token_hash bytea NOT NULL CONSTRAINT portal_sessions_token_hash
        CHECK (length(token_hash) = 32),
    contact_ids uuid[] NOT NULL,
    contact_id uuid,
    created_at timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    ended_at timestamptz
);
CREATE UNIQUE INDEX portal_sessions_token_unique ON public.portal_sessions (token_hash);
CREATE INDEX portal_sessions_contacts_idx ON public.portal_sessions USING gin (contact_ids);

CREATE TABLE public.portal_sign_in_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id uuid NOT NULL,
    address_lookup bytea,
    caller_lookup bytea NOT NULL,
    outcome text NOT NULL CONSTRAINT portal_sign_in_events_outcome
        CHECK (outcome IN ('sent', 'no_match', 'wrong_code', 'captcha_failed', 'signed_in')),
    at timestamptz NOT NULL
);
CREATE INDEX portal_sign_in_events_address_idx
    ON public.portal_sign_in_events (tenant_id, address_lookup, at);
CREATE INDEX portal_sign_in_events_caller_idx
    ON public.portal_sign_in_events (tenant_id, caller_lookup, at);

CREATE TABLE public.portal_change_requests (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT portal_change_requests_kind
        CHECK (kind IN ('details', 'insurance')),
    values_sealed bytea NOT NULL,
    status text NOT NULL CONSTRAINT portal_change_requests_status
        CHECK (status IN ('pending', 'approved', 'declined', 'withdrawn')),
    created_at timestamptz NOT NULL,
    account_id uuid REFERENCES public.portal_accounts (id),
    decided_at timestamptz,
    decided_by uuid,
    reason text NOT NULL DEFAULT '' CONSTRAINT portal_change_requests_reason
        CHECK (length(reason) <= 500),
    work_item_id uuid
);
CREATE INDEX portal_change_requests_status_idx
    ON public.portal_change_requests (tenant_id, status, created_at);
CREATE INDEX portal_change_requests_contact_idx
    ON public.portal_change_requests (tenant_id, contact_id, created_at DESC);

ALTER TABLE public.workqueue_items DROP CONSTRAINT workqueue_items_source;
ALTER TABLE public.workqueue_items ADD CONSTRAINT workqueue_items_source
    CHECK (source IN ('person', 'intake', 'orders', 'scheduling', 'inventory', 'billing',
                      'resupply', 'compliance', 'crm', 'payables', 'integrations', 'coverage',
                      'portal', 'legacy'));
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("tenant migrations are forward-only")
