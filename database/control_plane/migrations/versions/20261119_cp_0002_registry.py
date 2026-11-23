"""Tenant registry: one database per tenant on a cluster, its lifecycle and its hosts.

The `tenants` row becomes the registry entry (blueprint 16 §3): an immutable `key` that names
the tenant's database, the infrastructure `status` (separate from the business
`lifecycle_status`), the database reference (a secret-store path, never a password), the
schema version and migration state the fleet runner keeps, and a concurrency token.
`tenant_cluster` has one row in v1 (ADR-017). Only a verified `tenant_host` resolves a tenant.

Revision ID: cp_0002
Revises: cp_0001
Create Date: 2026-11-19
"""

from collections.abc import Sequence

from alembic import op

revision: str = "cp_0002"
down_revision: str | None = "cp_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.tenant_cluster (
    id uuid PRIMARY KEY,
    code varchar(64) NOT NULL UNIQUE,
    region varchar(32) NOT NULL,
    status varchar(20) NOT NULL DEFAULT 'open'
        CONSTRAINT tenant_cluster_status CHECK (status IN ('open', 'draining', 'closed', 'maintenance')),
    -- Secret-store paths, never addresses with passwords.
    postgres_endpoint_ref varchar(200) NOT NULL,
    pgbouncer_txn_endpoint_ref varchar(200) NOT NULL,
    tier varchar(32) NOT NULL DEFAULT 'shared',
    capacity_tenants integer NOT NULL DEFAULT 200,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    concurrency_token varchar(64) NOT NULL DEFAULT md5(random()::text)
);

ALTER TABLE public.tenants
    ADD COLUMN key varchar(40) NOT NULL DEFAULT ('t' || substr(md5(random()::text), 1, 12)),
    ADD COLUMN status varchar(20) NOT NULL DEFAULT 'provisioning',
    ADD COLUMN status_reason text,
    ADD COLUMN status_changed_at timestamptz,
    ADD COLUMN status_changed_by varchar(200),
    ADD COLUMN cluster_id uuid REFERENCES public.tenant_cluster(id) ON DELETE RESTRICT,
    ADD COLUMN data_region varchar(20) NOT NULL DEFAULT 'local',
    ADD COLUMN tier varchar(20) NOT NULL DEFAULT 'standard',
    ADD COLUMN database_name varchar(63),
    ADD COLUMN database_reference varchar(200),
    ADD COLUMN schema_version varchar(64),
    ADD COLUMN migration_state varchar(20) NOT NULL DEFAULT 'pending',
    ADD COLUMN last_migration_at timestamptz,
    ADD COLUMN last_migration_error text,
    ADD COLUMN migration_attempts smallint NOT NULL DEFAULT 0,
    ADD COLUMN migration_lease_owner varchar(128),
    ADD COLUMN migration_lease_expires_at timestamptz,
    ADD COLUMN credential_generation integer NOT NULL DEFAULT 1,
    ADD COLUMN key_material_id uuid,
    ADD COLUMN purge_after timestamptz,
    ADD COLUMN legal_hold boolean NOT NULL DEFAULT false,
    ADD COLUMN concurrency_token varchar(64) NOT NULL DEFAULT md5(random()::text),
    ADD CONSTRAINT tenants_key_unique UNIQUE (key),
    -- Short, lowercase, no hyphens: it names a database and roles, which Postgres caps at
    -- 63 characters (decision D14).
    ADD CONSTRAINT tenants_key_format CHECK (key ~ '^[a-z][a-z0-9]{2,39}$'),
    ADD CONSTRAINT tenants_status CHECK (status IN (
        'provisioning', 'provision_failed', 'active', 'suspended', 'retired', 'purged')),
    ADD CONSTRAINT tenants_tier CHECK (tier IN ('trial', 'standard', 'large', 'dedicated')),
    ADD CONSTRAINT tenants_migration_state CHECK (migration_state IN (
        'pending', 'running', 'current', 'failed', 'quarantined'));

CREATE INDEX tenants_status_idx ON public.tenants (status);
CREATE INDEX tenants_cluster_status_idx ON public.tenants (cluster_id, status);
CREATE INDEX tenants_migration_pending_idx ON public.tenants (migration_state)
    WHERE migration_state <> 'current';

CREATE TABLE public.tenant_host (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    host varchar(256) NOT NULL UNIQUE CONSTRAINT tenant_host_lowercase CHECK (host = lower(host)),
    is_verified boolean NOT NULL DEFAULT false,
    verified_at timestamptz,
    verification_method varchar(20)
        CONSTRAINT tenant_host_method CHECK (verification_method IN ('dns-txt', 'operator')),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE public.tenant_operation (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    kind varchar(32) NOT NULL,
    state varchar(20) NOT NULL DEFAULT 'queued'
        CONSTRAINT tenant_operation_state CHECK (state IN ('queued', 'running', 'succeeded', 'failed')),
    attempts smallint NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz,
    error text,
    progress jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX tenant_operation_open_idx ON public.tenant_operation (state, created_at)
    WHERE state IN ('queued', 'running');

-- Append-only operator trail; survives the tenant database.
CREATE TABLE public.tenant_lifecycle_event (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    from_status varchar(20),
    to_status varchar(20) NOT NULL,
    action varchar(40) NOT NULL,
    actor varchar(200) NOT NULL,
    reason_code varchar(64),
    occurred_at timestamptz NOT NULL DEFAULT now(),
    detail jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX tenant_lifecycle_event_tenant_idx ON public.tenant_lifecycle_event (tenant_id, occurred_at);

GRANT SELECT, INSERT, UPDATE, DELETE ON public.tenant_cluster, public.tenant_host,
    public.tenant_operation TO connect_app;
GRANT SELECT, INSERT ON public.tenant_lifecycle_event TO connect_app;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
