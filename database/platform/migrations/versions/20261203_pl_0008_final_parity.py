"""Final parity round: platform-wide tables.

Each section below is written by one area of the final parity round. Every change is
additive. Forward-only.

Revision ID: pl_0008
Revises: pl_0007
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa  # noqa: F401
from alembic import op  # noqa: F401

revision: str = "pl_0008"
down_revision: str | None = "pl_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    _org_settings()
    _sso_and_api_accounts()
    _templates_and_mailboxes()
    _audit()
    _crm()
    _reporting()
    _workqueue()
    _workflows()
    _ai()
    _ai_agents()
    _loader()


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")


# --- org_settings: owned by the org_settings area; edit only this function ---
_ORG = """
CREATE TABLE public.platform_short_codes (
    code text PRIMARY KEY CHECK (code ~ '^[a-z0-9]{7}$'),
    tenant_id uuid NOT NULL,
    created_at timestamptz NOT NULL
);

CREATE TABLE public.platform_app_versions (
    platform text PRIMARY KEY CHECK (platform IN ('ios', 'android')),
    minimum text NOT NULL CHECK (minimum ~ '^[0-9]{1,4}(\\.[0-9]{1,4}){0,2}$'),
    latest text NOT NULL CHECK (latest ~ '^[0-9]{1,4}(\\.[0-9]{1,4}){0,2}$'),
    message text NOT NULL DEFAULT '' CHECK (length(message) <= 300),
    store_url text NOT NULL DEFAULT '' CHECK (store_url = '' OR left(store_url, 8) = 'https://'),
    updated_at timestamptz NOT NULL,
    updated_by text NOT NULL,
    updated_by_id uuid NOT NULL
);

GRANT SELECT, INSERT ON public.platform_short_codes TO connect_app;
GRANT SELECT, INSERT, UPDATE ON public.platform_app_versions TO connect_app;
"""


def _org_settings() -> None:
    op.get_bind().exec_driver_sql(_ORG)


# --- sso_and_api_accounts: owned by the sso_and_api_accounts area; edit only this function ---
# A SAML sign-in the BFF started: found by a hash of the RelayState it sent, used once.
_SAML_REQUESTS = """
CREATE TABLE public.bff_saml_request (
    relay_hash varchar(64) PRIMARY KEY,
    tenant_id uuid NOT NULL,
    request_id varchar(64) NOT NULL,
    login_challenge_sealed text NOT NULL,
    created_at timestamptz NOT NULL
);
CREATE INDEX bff_saml_request_created ON public.bff_saml_request (created_at);
GRANT SELECT, INSERT, DELETE ON public.bff_saml_request TO connect_app;
"""


def _sso_and_api_accounts() -> None:
    op.get_bind().exec_driver_sql(_SAML_REQUESTS)


# --- templates_and_mailboxes: owned by the templates_and_mailboxes area; edit only this function ---
# The integration log: one row per call to an outside service, with no column for a
# payload, an address or a message. On the platform line so staff can look across
# organizations; each organization reads only its own rows. Rows older than the
# organization's keep days (default 30) are removed daily.
_INTEGRATION_LOG = """
CREATE TABLE public.integration_call_log (
    id uuid PRIMARY KEY,
    called_at timestamptz NOT NULL,
    tenant_id uuid,
    vendor text NOT NULL CHECK (length(vendor) BETWEEN 1 AND 40),
    operation text NOT NULL CHECK (length(operation) BETWEEN 1 AND 60),
    outcome text NOT NULL CHECK (outcome IN ('ok', 'failed', 'refused', 'not_set_up')),
    duration_ms integer NOT NULL CHECK (duration_ms >= 0),
    correlation_id text NOT NULL DEFAULT '' CHECK (length(correlation_id) <= 100),
    status_code integer CHECK (status_code IS NULL OR status_code BETWEEN 100 AND 599),
    error_kind text NOT NULL DEFAULT '' CHECK (length(error_kind) <= 80)
);
CREATE INDEX integration_call_log_tenant_time
    ON public.integration_call_log (tenant_id, called_at DESC);
CREATE INDEX integration_call_log_time ON public.integration_call_log (called_at DESC);

CREATE TABLE public.integration_log_settings (
    tenant_id uuid PRIMARY KEY,
    keep_days integer NOT NULL CHECK (keep_days IN (7, 30, 90, 180, 365)),
    updated_at timestamptz NOT NULL,
    updated_by uuid NOT NULL
);

GRANT SELECT, INSERT, DELETE ON public.integration_call_log TO connect_app;
GRANT SELECT, INSERT, UPDATE ON public.integration_log_settings TO connect_app;
"""


def _templates_and_mailboxes() -> None:
    op.get_bind().exec_driver_sql(_INTEGRATION_LOG)


# --- audit: owned by the audit area; edit only this function ---
def _audit() -> None:
    pass


# --- crm: owned by the crm area; edit only this function ---
def _crm() -> None:
    pass


# --- reporting: owned by the reporting area; edit only this function ---
def _reporting() -> None:
    pass


# --- workqueue: owned by the workqueue area; edit only this function ---
def _workqueue() -> None:
    pass


# --- workflows: owned by the workflows area; edit only this function ---
def _workflows() -> None:
    pass


# --- ai: owned by the ai area; edit only this function ---
def _ai() -> None:
    pass


# --- ai_agents: owned by the ai_agents area; edit only this function ---
def _ai_agents() -> None:
    pass


# --- loader: owned by the loader area; edit only this function ---
_LOADER = """
CREATE TABLE public.loader_saved_mappings (
    id uuid PRIMARY KEY,
    kind text NOT NULL CHECK (kind ~ '^[a-z_]{1,40}$'),
    name text NOT NULL CHECK (length(name) BETWEEN 2 AND 80),
    mapping jsonb NOT NULL,
    created_by text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    UNIQUE (kind, name)
);

GRANT SELECT, INSERT, UPDATE, DELETE ON public.loader_saved_mappings TO connect_app;
"""


def _loader() -> None:
    op.get_bind().exec_driver_sql(_LOADER)
