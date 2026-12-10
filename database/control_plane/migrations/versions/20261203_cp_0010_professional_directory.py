"""Which organizations a doctor signs in to on the doctor portal (the "My organizations"
switcher), off unless the platform setting `CONNECT_PRO_ORGANIZATIONS` is on.

`professional_directory` keeps only a SHA-256 key of a doctor's NPI and a phone or email
they proved they hold by a one-time code, and the tenant id. No name, no address, no PHI:
the same doctor in two organizations has the same key only when both say the same NPI and
the doctor proved the same phone or email in each. Switching to another organization still
needs that organization's own code; nothing here signs anyone in.

Revision ID: cp_0010
Revises: cp_0009
Create Date: 2026-12-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "cp_0010"
down_revision: str | None = "cp_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.professional_directory (
    key_hash text NOT NULL CONSTRAINT professional_directory_hash CHECK (length(key_hash) = 64),
    tenant_id uuid NOT NULL REFERENCES public.tenants (id) ON DELETE CASCADE,
    noted_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (key_hash, tenant_id)
);
CREATE INDEX professional_directory_tenant_idx ON public.professional_directory (tenant_id);

GRANT SELECT, INSERT, UPDATE, DELETE ON public.professional_directory TO connect_app;

-- Read and written only by the platform as staff (the portal host); never by a client.
ALTER TABLE public.professional_directory ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.professional_directory FORCE ROW LEVEL SECURITY;
CREATE POLICY professional_directory_staff ON public.professional_directory
    USING (current_setting('app.principal_kind', true) = 'staff')
    WITH CHECK (current_setting('app.principal_kind', true) = 'staff');
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
