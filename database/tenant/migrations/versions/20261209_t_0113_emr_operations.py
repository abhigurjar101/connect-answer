"""The client's own order system: optional operations, external ids and their history (GF16).

New tables, named for the integrations module:

- `integrations_emr_settings`: per order system, the optional operations the client switched
  on (none by default) and the field map (our neutral field to the system's field name).
- `integrations_emr_links`: the id the order system gave one of our records (patient, order,
  document). One per system, kind and record, so a record is never added there twice.
- `integrations_emr_operations`: every attempt at an operation, with who asked, when, the
  idempotency key, the outcome and the ids that came back. No patient data.

Forward-only.

Revision ID: t_0113
Revises: t_0112
Create Date: 2026-12-09
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0113"
down_revision: str | None = "t_0111"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.integrations_emr_settings (
    tenant_id uuid NOT NULL,
    system text NOT NULL CONSTRAINT integrations_emr_settings_system CHECK (system <> ''),
    enabled jsonb NOT NULL DEFAULT '[]',
    field_map jsonb NOT NULL DEFAULT '[]',
    updated_at timestamptz,
    updated_by uuid,
    PRIMARY KEY (tenant_id, system)
);

CREATE TABLE public.integrations_emr_operations (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    system text NOT NULL,
    operation text NOT NULL CONSTRAINT integrations_emr_operations_operation
        CHECK (operation IN ('orders.enter', 'orders.read', 'patients.search',
            'patients.create', 'patients.update', 'documents.to_patient',
            'documents.to_order', 'orders.status')),
    idempotency_key text NOT NULL CONSTRAINT integrations_emr_operations_key
        CHECK (idempotency_key <> ''),
    record_type text NOT NULL,
    record_id uuid NOT NULL,
    state text NOT NULL CONSTRAINT integrations_emr_operations_state
        CHECK (state IN ('pending', 'done', 'not_supported', 'not_enabled',
            'needs_person', 'failed')),
    attempt integer NOT NULL DEFAULT 1 CONSTRAINT integrations_emr_operations_attempt
        CHECK (attempt > 0),
    by_user uuid,
    by_module text NOT NULL DEFAULT '',
    external_id text NOT NULL DEFAULT '',
    patient_external_id text NOT NULL DEFAULT '',
    already boolean NOT NULL DEFAULT false,
    problem text NOT NULL DEFAULT '',
    work_item_id uuid,
    started_at timestamptz NOT NULL,
    finished_at timestamptz
);
CREATE INDEX integrations_emr_operations_by_key
    ON public.integrations_emr_operations (tenant_id, system, operation, idempotency_key);
CREATE INDEX integrations_emr_operations_by_record
    ON public.integrations_emr_operations (tenant_id, record_type, record_id);
CREATE INDEX integrations_emr_operations_newest
    ON public.integrations_emr_operations (tenant_id, started_at DESC);

CREATE TABLE public.integrations_emr_links (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    system text NOT NULL,
    kind text NOT NULL CONSTRAINT integrations_emr_links_kind
        CHECK (kind IN ('patient', 'order', 'document')),
    record_type text NOT NULL,
    record_id uuid NOT NULL,
    external_id text NOT NULL CONSTRAINT integrations_emr_links_external_id
        CHECK (external_id <> ''),
    patient_external_id text NOT NULL DEFAULT '',
    operation_id uuid REFERENCES public.integrations_emr_operations (id),
    created_at timestamptz NOT NULL,
    CONSTRAINT integrations_emr_links_one_per_record
        UNIQUE (tenant_id, system, kind, record_type, record_id)
);
CREATE INDEX integrations_emr_links_by_external
    ON public.integrations_emr_links (tenant_id, system, kind, external_id);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
