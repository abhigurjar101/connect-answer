"""Field encryption (D38): the organization's wrapped data keys, and sealed columns for its
tax id and its people's phone numbers.

`tenant_data_key` holds data keys only as the KEK wrapped them; `kek_ref` names that KEK.
At most one key is active (`retired_at IS NULL`); retired keys stay so old values open.

The plaintext columns stay for now and are emptied as rows are saved again; reads prefer the
sealed column. `connect-migrate seal-fields` seals what is left, after which a later
migration can drop the plaintext columns.

Revision ID: t_0005
Revises: t_0004
Create Date: 2026-11-21
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0005"
down_revision: str | None = "t_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.tenant_data_key (
    id uuid PRIMARY KEY,
    kek_ref text NOT NULL CONSTRAINT tenant_data_key_kek_ref CHECK (length(kek_ref) BETWEEN 1 AND 400),
    wrapped_key bytea NOT NULL CONSTRAINT tenant_data_key_wrapped CHECK (length(wrapped_key) BETWEEN 32 AND 1024),
    created_at timestamptz NOT NULL DEFAULT now(),
    retired_at timestamptz
);
CREATE UNIQUE INDEX tenant_data_key_one_active ON public.tenant_data_key ((true))
    WHERE retired_at IS NULL;

ALTER TABLE public.tenant_profiles ADD COLUMN tax_id_sealed bytea;
ALTER TABLE public.app_user ADD COLUMN phone_sealed bytea;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
