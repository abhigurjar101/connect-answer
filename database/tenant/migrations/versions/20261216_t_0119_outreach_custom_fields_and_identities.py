"""Tenant custom fields catalog and extended lead identity columns (Task 16981, Phase 2).

Adds:
- `tenant_custom_fields`: tenant-defined custom fields per entity_type, searchable and
  exposed to Sam / campaigns / workflows / reporting without cross-module FKs.
- `sales_leads.custom_fields` (GIN-indexed JSONB), `phone_e164`, and
  `composite_identity_hash` for phone/composite duplicate resolution.
- Replaces `sales_leads_email_unique` with a partial unique index `(tenant_id, email)
  WHERE email <> ''` so phone-only or OCR-extracted contacts without an email do not
  collide on empty string.

Forward-only (ADR-007).

Revision ID: t_0119
Revises: t_0118
Create Date: 2026-12-16
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0119"
down_revision: str | None = "t_0118"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.tenant_custom_fields (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    entity_type text NOT NULL,
    field_key text NOT NULL,
    display_label text NOT NULL,
    data_type text NOT NULL DEFAULT 'text'
        CONSTRAINT tenant_custom_fields_data_type
        CHECK (data_type IN (
            'text', 'number', 'currency', 'date', 'boolean',
            'email', 'phone', 'url', 'enum'
        )),
    validation_rules jsonb NOT NULL DEFAULT '{}'::jsonb,
    is_searchable boolean NOT NULL DEFAULT true,
    exposed_to_ai boolean NOT NULL DEFAULT true,
    created_by_job_id uuid,
    created_at timestamptz NOT NULL,
    CONSTRAINT tenant_custom_fields_once UNIQUE (tenant_id, entity_type, field_key)
);
CREATE INDEX tenant_custom_fields_entity_idx
    ON public.tenant_custom_fields (tenant_id, entity_type);

ALTER TABLE public.sales_leads
    ADD COLUMN custom_fields jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN phone_e164 text NOT NULL DEFAULT '',
    ADD COLUMN composite_identity_hash text NOT NULL DEFAULT '';

CREATE INDEX sales_leads_custom_fields_gin
    ON public.sales_leads USING gin (custom_fields);
CREATE INDEX sales_leads_phone_e164_idx
    ON public.sales_leads (tenant_id, phone_e164)
    WHERE phone_e164 <> '';
CREATE INDEX sales_leads_composite_hash_idx
    ON public.sales_leads (tenant_id, composite_identity_hash)
    WHERE composite_identity_hash <> '';

ALTER TABLE public.sales_leads DROP CONSTRAINT IF EXISTS sales_leads_email_unique;
CREATE UNIQUE INDEX sales_leads_email_unique
    ON public.sales_leads (tenant_id, email)
    WHERE email <> '';
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
