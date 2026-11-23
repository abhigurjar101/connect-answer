"""Sign-ups whose organization has no database yet (decision D34).

People move into tenant databases (blueprint 05a §3, D30). An owner who has signed up but not
verified has no organization database yet (D22), so the sign-up waits here: name, email,
password hash, terms and the verification token. After verification the worker provisions the
database, creates the owner's account there and deletes this row.

The old shared-database people tables (users, user_credentials, user_sessions, user_tokens,
tenant_memberships, tenant_invitations) stay, unread, until `connect-migrate identity-move` has
copied them into the tenant databases; a later revision drops them. `auth_events` stays: it
throttles sign-up and verification, which happen before an organization database exists.

Revision ID: cp_0004
Revises: cp_0003
Create Date: 2026-11-20
"""

from collections.abc import Sequence

from alembic import op

revision: str = "cp_0004"
down_revision: str | None = "cp_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.pending_registration (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES public.tenants (id) ON DELETE CASCADE,
    email text NOT NULL CONSTRAINT pending_registration_email_lowercase CHECK (email = lower(email)),
    full_name text NOT NULL,
    phone text NOT NULL DEFAULT '',
    password_hash text NOT NULL,
    terms_version text NOT NULL,
    terms_accepted_at timestamptz NOT NULL,
    verify_token_hash text,
    verify_expires_at timestamptz,
    verified_at timestamptz,
    created_at timestamptz NOT NULL,
    CONSTRAINT pending_registration_one_per_tenant UNIQUE (tenant_id)
);
CREATE UNIQUE INDEX pending_registration_token_unique ON public.pending_registration
    (verify_token_hash) WHERE verify_token_hash IS NOT NULL;
CREATE INDEX pending_registration_email_idx ON public.pending_registration (email);
GRANT SELECT, INSERT, UPDATE, DELETE ON public.pending_registration TO connect_app;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
