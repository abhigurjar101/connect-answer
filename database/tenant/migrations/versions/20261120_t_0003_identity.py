"""People, sign-in records and the permission catalog, in each organization's own database.

Blueprint 05a §3 and 09 §1; decisions D23, D30, D34. Every person is an `app_user` of exactly
one organization (one account per organization). Roles are `owner`, `admin` and `member`;
what each may do comes from the permission catalog: `auth_feature` → `auth_functionality`,
granted per role (`role_permission`) and per person (`user_permission`) at level 0 deny,
1 read or 2 write. A deny anywhere wins. The catalog is defined in code and synced into each
database by the fleet runner; the migration only seeds the three system roles.

`tenant_id` stays on the rows that had it in the shared database, like every other tenant
table, so queries keep their shape; the database itself is the boundary.

Revision ID: t_0003
Revises: t_0002
Create Date: 2026-11-20
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0003"
down_revision: str | None = "t_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.app_user (
    id uuid PRIMARY KEY,
    email text NOT NULL CONSTRAINT app_user_email_lowercase CHECK (email = lower(email)),
    full_name text NOT NULL,
    phone text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT 'active'
        CONSTRAINT app_user_status CHECK (status IN ('active', 'disabled')),
    email_verified_at timestamptz,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    terms_version text NOT NULL DEFAULT '',
    terms_accepted_at timestamptz,
    CONSTRAINT app_user_email_unique UNIQUE (email)
);

CREATE TABLE public.user_credential (
    user_id uuid PRIMARY KEY REFERENCES public.app_user (id) ON DELETE CASCADE,
    password_hash text NOT NULL,
    updated_at timestamptz NOT NULL
);

CREATE TABLE public.user_session (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES public.app_user (id) ON DELETE CASCADE,
    token_hash text NOT NULL CONSTRAINT user_session_token_unique UNIQUE,
    created_at timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    user_agent text NOT NULL DEFAULT '',
    client_hash text NOT NULL DEFAULT ''
);
CREATE INDEX user_session_user_idx ON public.user_session (user_id);
CREATE INDEX user_session_expires_idx ON public.user_session (expires_at);

CREATE TABLE public.user_token (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES public.app_user (id) ON DELETE CASCADE,
    purpose text NOT NULL
        CONSTRAINT user_token_purpose CHECK (purpose IN ('verify_email', 'reset_password')),
    token_hash text NOT NULL CONSTRAINT user_token_hash_unique UNIQUE,
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    used_at timestamptz
);
CREATE INDEX user_token_user_idx ON public.user_token (user_id, purpose);

CREATE TABLE public.auth_event (
    id uuid PRIMARY KEY,
    occurred_at timestamptz NOT NULL,
    event_type text NOT NULL,
    user_id uuid,
    subject_hash text NOT NULL DEFAULT '',
    client_hash text NOT NULL DEFAULT ''
);
CREATE INDEX auth_event_subject_idx ON public.auth_event (event_type, subject_hash, occurred_at);
CREATE INDEX auth_event_client_idx ON public.auth_event (event_type, client_hash, occurred_at);
CREATE INDEX auth_event_user_idx ON public.auth_event (user_id);

CREATE TABLE public.role (
    code varchar(32) PRIMARY KEY,
    name text NOT NULL,
    is_system boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO public.role (code, name, is_system) VALUES
    ('owner', 'Owner', true),
    ('admin', 'Administrator', true),
    ('member', 'Member', true);

CREATE TABLE public.user_role (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES public.app_user (id) ON DELETE CASCADE,
    role text NOT NULL REFERENCES public.role (code),
    created_at timestamptz NOT NULL,
    CONSTRAINT user_role_one_per_person UNIQUE (user_id)
);
CREATE INDEX user_role_tenant_idx ON public.user_role (tenant_id);

CREATE TABLE public.auth_feature (
    code varchar(64) PRIMARY KEY,
    module varchar(32) NOT NULL,
    name text NOT NULL,
    is_active boolean NOT NULL DEFAULT true,
    synced_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE public.auth_functionality (
    code varchar(96) PRIMARY KEY,
    feature_code varchar(64) NOT NULL REFERENCES public.auth_feature (code),
    name text NOT NULL,
    is_active boolean NOT NULL DEFAULT true,
    synced_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE public.role_permission (
    role_code varchar(32) NOT NULL REFERENCES public.role (code) ON DELETE CASCADE,
    functionality_code varchar(96) NOT NULL REFERENCES public.auth_functionality (code),
    level smallint NOT NULL CONSTRAINT role_permission_level CHECK (level BETWEEN 0 AND 2),
    PRIMARY KEY (role_code, functionality_code)
);

CREATE TABLE public.user_permission (
    user_id uuid NOT NULL REFERENCES public.app_user (id) ON DELETE CASCADE,
    functionality_code varchar(96) NOT NULL REFERENCES public.auth_functionality (code),
    level smallint NOT NULL CONSTRAINT user_permission_level CHECK (level BETWEEN 0 AND 2),
    granted_by uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, functionality_code)
);

CREATE TABLE public.tenant_invitation (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    email text NOT NULL CONSTRAINT tenant_invitation_email_lowercase CHECK (email = lower(email)),
    role text NOT NULL CONSTRAINT tenant_invitation_role CHECK (role IN ('admin', 'member')),
    token_hash text,
    invited_by uuid NOT NULL,
    created_at timestamptz NOT NULL,
    expires_at timestamptz,
    accepted_at timestamptz,
    revoked_at timestamptz
);
CREATE UNIQUE INDEX tenant_invitation_open_unique ON public.tenant_invitation (email)
    WHERE accepted_at IS NULL AND revoked_at IS NULL;
CREATE UNIQUE INDEX tenant_invitation_token_unique ON public.tenant_invitation (token_hash)
    WHERE token_hash IS NOT NULL;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
