"""Universal Intelligent File Import Engine tables (Task 16981, Phase 1).

Adds reusable tenant-scoped tables for multi-format file imports:
- `import_mapping_profiles`: order-invariant saved header signatures & column mappings
- `import_jobs`: async job lifecycle, options, summary counts, idempotency & concurrency token
- `import_files`: uploaded file metadata, SHA-256, object-store key, AV status, sheet metadata
- `import_rows`: staged row payloads (raw + normalized), identity keys, classification & errors
- `import_record_changes`: record-level before/after snapshots for auditability & safe rollback
- `import_audit_logs`: immutable import lifecycle events

Forward-only (ADR-007).

Revision ID: t_0118
Revises: t_0117
Create Date: 2026-12-16
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0118"
down_revision: str | None = "t_0117"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.import_mapping_profiles (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    entity_type text NOT NULL,
    name text NOT NULL DEFAULT '',
    header_signature text NOT NULL,
    headers jsonb NOT NULL DEFAULT '[]'::jsonb,
    mapping jsonb NOT NULL DEFAULT '{}'::jsonb,
    approved_by uuid,
    usage_count integer NOT NULL DEFAULT 1,
    last_used_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE INDEX import_mapping_profiles_lookup_idx
    ON public.import_mapping_profiles (tenant_id, entity_type, header_signature);

CREATE TABLE public.import_jobs (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    entity_type text NOT NULL,
    target_scope_id text NOT NULL DEFAULT '',
    origin text NOT NULL DEFAULT 'wizard',
    source_name text NOT NULL DEFAULT '',
    status text NOT NULL CONSTRAINT import_jobs_status
        CHECK (status IN (
            'uploading', 'scanning', 'analyzing', 'ready_for_review',
            'queued', 'processing', 'completed', 'partial_success',
            'failed', 'cancelled', 'rolled_back'
        )),
    idempotency_key text NOT NULL DEFAULT '',
    conflict_policy text NOT NULL DEFAULT 'enrich_missing'
        CONSTRAINT import_jobs_conflict_policy
        CHECK (conflict_policy IN ('skip', 'enrich_missing', 'update_existing', 'manual_review')),
    allow_blank_overwrite boolean NOT NULL DEFAULT false,
    options jsonb NOT NULL DEFAULT '{}'::jsonb,
    mapping_config jsonb NOT NULL DEFAULT '{}'::jsonb,
    summary_counts jsonb NOT NULL DEFAULT '{}'::jsonb,
    mapping_profile_id uuid REFERENCES public.import_mapping_profiles (id) ON DELETE SET NULL,
    cancel_requested boolean NOT NULL DEFAULT false,
    error_message text NOT NULL DEFAULT '',
    concurrency_token uuid NOT NULL,
    created_by uuid,
    created_at timestamptz NOT NULL,
    started_at timestamptz,
    completed_at timestamptz,
    retention_expires_at timestamptz
);
CREATE UNIQUE INDEX import_jobs_idempotency_once
    ON public.import_jobs (tenant_id, idempotency_key)
    WHERE idempotency_key <> '';
CREATE INDEX import_jobs_list_idx
    ON public.import_jobs (tenant_id, created_at DESC);

CREATE TABLE public.import_files (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    job_id uuid NOT NULL REFERENCES public.import_jobs (id) ON DELETE CASCADE,
    original_filename text NOT NULL,
    mime_type text NOT NULL DEFAULT '',
    file_sha256 text NOT NULL,
    size_bytes bigint NOT NULL,
    object_key text NOT NULL DEFAULT '',
    av_scan_status text NOT NULL DEFAULT 'pending'
        CONSTRAINT import_files_av_status
        CHECK (av_scan_status IN ('pending', 'clean', 'infected', 'skipped')),
    detected_encoding text NOT NULL DEFAULT '',
    sheet_metadata jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at timestamptz NOT NULL
);
CREATE INDEX import_files_job_idx
    ON public.import_files (job_id);

CREATE TABLE public.import_rows (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    job_id uuid NOT NULL REFERENCES public.import_jobs (id) ON DELETE CASCADE,
    file_id uuid NOT NULL REFERENCES public.import_files (id) ON DELETE CASCADE,
    sheet_name text NOT NULL DEFAULT '',
    row_index integer NOT NULL,
    row_content_hash text NOT NULL DEFAULT '',
    raw_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    normalized_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    identity_keys jsonb NOT NULL DEFAULT '{}'::jsonb,
    classification text NOT NULL DEFAULT 'pending'
        CONSTRAINT import_rows_classification
        CHECK (classification IN (
            'pending', 'new', 'duplicate', 'enrich', 'update',
            'potential_conflict', 'stopped', 'invalid', 'skipped'
        )),
    matched_record_id text NOT NULL DEFAULT '',
    match_method text NOT NULL DEFAULT '',
    match_confidence double precision,
    validation_errors jsonb NOT NULL DEFAULT '[]'::jsonb,
    extraction_uncertainties jsonb NOT NULL DEFAULT '[]'::jsonb,
    user_resolution jsonb NOT NULL DEFAULT '{}'::jsonb,
    apply_status text NOT NULL DEFAULT 'pending'
        CONSTRAINT import_rows_apply_status
        CHECK (apply_status IN ('pending', 'applied', 'failed', 'skipped', 'rolled_back')),
    apply_error text NOT NULL DEFAULT ''
);
CREATE INDEX import_rows_job_class_idx
    ON public.import_rows (job_id, classification, row_index);
CREATE INDEX import_rows_job_apply_idx
    ON public.import_rows (job_id, apply_status, row_index);

CREATE TABLE public.import_record_changes (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    job_id uuid NOT NULL REFERENCES public.import_jobs (id) ON DELETE CASCADE,
    import_row_id uuid NOT NULL REFERENCES public.import_rows (id) ON DELETE CASCADE,
    entity_type text NOT NULL,
    record_id text NOT NULL,
    operation text NOT NULL CONSTRAINT import_record_changes_operation
        CHECK (operation IN ('insert', 'update', 'enrich')),
    before_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
    after_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
    changed_fields jsonb NOT NULL DEFAULT '[]'::jsonb,
    rolled_back_at timestamptz,
    rollback_status text NOT NULL DEFAULT ''
        CONSTRAINT import_record_changes_rollback_status
        CHECK (rollback_status IN ('', 'reverted', 'skipped_conflict', 'partial_conflict')),
    rollback_note text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL
);
CREATE INDEX import_record_changes_job_idx
    ON public.import_record_changes (job_id, created_at DESC);

CREATE TABLE public.import_audit_logs (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    job_id uuid NOT NULL REFERENCES public.import_jobs (id) ON DELETE CASCADE,
    actor_id uuid,
    action text NOT NULL,
    details jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL
);
CREATE INDEX import_audit_logs_job_idx
    ON public.import_audit_logs (job_id, created_at DESC);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
