"""Passkeys (WebAuthn) for the organization's people (D40).

A passkey is a public key; the private key never leaves the person's device or password
manager, so nothing here needs sealing. `credential_id` is unique: one device key belongs to
one person. `sign_count` lets a cloned authenticator be noticed when the device keeps a
counter (synced passkeys report 0). `user_passkey_challenge` holds the one-use challenge
between asking the browser for a new passkey and receiving it.

Revision ID: t_0007
Revises: t_0006
Create Date: 2026-11-22
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0007"
down_revision: str | None = "t_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.user_passkey (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES public.app_user (id) ON DELETE CASCADE,
    credential_id bytea NOT NULL CONSTRAINT user_passkey_credential_unique UNIQUE,
    public_key bytea NOT NULL,
    sign_count bigint NOT NULL DEFAULT 0 CONSTRAINT user_passkey_count CHECK (sign_count >= 0),
    transports text[] NOT NULL DEFAULT '{}',
    backed_up boolean NOT NULL DEFAULT false,
    name text NOT NULL CONSTRAINT user_passkey_name CHECK (length(name) BETWEEN 1 AND 60),
    created_at timestamptz NOT NULL,
    last_used_at timestamptz
);
CREATE INDEX user_passkey_user_idx ON public.user_passkey (user_id);

CREATE TABLE public.user_passkey_challenge (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES public.app_user (id) ON DELETE CASCADE,
    challenge bytea NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX user_passkey_challenge_user_idx ON public.user_passkey_challenge (user_id);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
