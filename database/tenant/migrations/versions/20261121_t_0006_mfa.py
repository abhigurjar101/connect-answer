"""Second factors for the organization's people: authenticator apps (TOTP) and recovery
codes (D39).

The TOTP secret is stored sealed with the organization's field key (D38), never in
plaintext. A factor counts once confirmed with a first code; one confirmed authenticator
per person. `last_step` refuses a code seen before. Recovery codes are stored as hashes and
used once.

Revision ID: t_0006
Revises: t_0005
Create Date: 2026-11-21
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0006"
down_revision: str | None = "t_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.user_mfa_factor (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES public.app_user (id) ON DELETE CASCADE,
    kind text NOT NULL CONSTRAINT user_mfa_factor_kind CHECK (kind IN ('totp')),
    secret_sealed bytea NOT NULL,
    created_at timestamptz NOT NULL,
    confirmed_at timestamptz,
    last_used_at timestamptz,
    last_step bigint
);
CREATE UNIQUE INDEX user_mfa_factor_one_totp ON public.user_mfa_factor (user_id)
    WHERE kind = 'totp' AND confirmed_at IS NOT NULL;
CREATE INDEX user_mfa_factor_user_idx ON public.user_mfa_factor (user_id);

CREATE TABLE public.user_recovery_code (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES public.app_user (id) ON DELETE CASCADE,
    code_hash text NOT NULL CONSTRAINT user_recovery_code_hash CHECK (length(code_hash) = 64),
    created_at timestamptz NOT NULL,
    used_at timestamptz
);
CREATE UNIQUE INDEX user_recovery_code_unique ON public.user_recovery_code (user_id, code_hash);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
