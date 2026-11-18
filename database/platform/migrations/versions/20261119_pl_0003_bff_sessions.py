"""BFF sessions and pending sign-ins (ADR-003, decisions D6 and D7).

The browser holds only an opaque cookie; this table holds the tokens Hydra issued, encrypted
with the environment's key, and the session's idle and absolute limits. A pending sign-in
keeps the PKCE verifier and the return address between `/bff/login` and `/bff/callback`.
Rows are looked up by a hash of the cookie or state value, never by the value itself.

Revision ID: pl_0003
Revises: pl_0002
Create Date: 2026-11-19
"""

from collections.abc import Sequence

from alembic import op

revision: str = "pl_0003"
down_revision: str | None = "pl_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.bff_session (
    id uuid PRIMARY KEY,
    cookie_hash varchar(64) NOT NULL UNIQUE,
    user_id uuid NOT NULL,
    tenant_key varchar(40) NOT NULL,
    hydra_sid varchar(128) NOT NULL DEFAULT '',
    access_token_sealed text NOT NULL,
    refresh_token_sealed text NOT NULL,
    id_token_sealed text NOT NULL DEFAULT '',
    access_expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL,
    absolute_expires_at timestamptz NOT NULL
);
CREATE INDEX bff_session_user_idx ON public.bff_session (user_id);
CREATE INDEX bff_session_sid_idx ON public.bff_session (hydra_sid) WHERE hydra_sid <> '';
CREATE INDEX bff_session_expiry_idx ON public.bff_session (absolute_expires_at);

CREATE TABLE public.bff_pending_login (
    state_hash varchar(64) PRIMARY KEY,
    verifier_sealed text NOT NULL,
    return_to varchar(512) NOT NULL,
    created_at timestamptz NOT NULL
);

GRANT SELECT, INSERT, UPDATE, DELETE ON public.bff_session, public.bff_pending_login TO connect_app;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
