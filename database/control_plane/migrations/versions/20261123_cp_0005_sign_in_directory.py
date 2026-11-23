"""Which organizations an email address or a passkey belongs to, so people sign in without
typing an organization code (decision D41).

Accounts live in each organization's own database (D30). To sign in with only an email and
password, or a passkey, the sign-in has to know which databases to ask. These two tables say
so, and nothing more: the email is kept only as a SHA-256 hash of its lowercase form, the
passkey only as a hash of its credential id. Rows are written after the organization's own
commit and can always be rebuilt from the organization databases (`connect-migrate
sign-in-directory`), so a missing row costs a sign-in, never data.

Revision ID: cp_0005
Revises: cp_0004
Create Date: 2026-11-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "cp_0005"
down_revision: str | None = "cp_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.sign_in_directory (
    email_hash text NOT NULL CONSTRAINT sign_in_directory_hash CHECK (length(email_hash) = 64),
    tenant_id uuid NOT NULL REFERENCES public.tenants (id) ON DELETE CASCADE,
    PRIMARY KEY (email_hash, tenant_id)
);
CREATE INDEX sign_in_directory_tenant_idx ON public.sign_in_directory (tenant_id);

CREATE TABLE public.passkey_directory (
    credential_hash text PRIMARY KEY
        CONSTRAINT passkey_directory_hash CHECK (length(credential_hash) = 64),
    tenant_id uuid NOT NULL REFERENCES public.tenants (id) ON DELETE CASCADE
);
CREATE INDEX passkey_directory_tenant_idx ON public.passkey_directory (tenant_id);

GRANT SELECT, INSERT, UPDATE, DELETE ON public.sign_in_directory TO connect_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.passkey_directory TO connect_app;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
