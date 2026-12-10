"""A branch's billing identity (wave 1, step 2).

Every new column is optional and empty by default, so a client that does not bill
insurance sees no change. The tax id is stored only sealed (D38), bound to the branch's
row. At most one branch of a tenant is the default for billing; the partial unique index
refuses a second. `active` lets a branch that records point at be deactivated instead of
deleted. `legacy_id` and `source` are kept for loading the existing product's branches
later; nothing writes them yet.

Revision ID: t_0019
Revises: t_0018
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0019"
down_revision: str | None = "t_0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.tenant_branches ADD COLUMN tax_id_sealed bytea;
ALTER TABLE public.tenant_branches ADD COLUMN ptan text NOT NULL DEFAULT ''
    CONSTRAINT tenant_branches_ptan CHECK (ptan ~ '^[A-Z0-9]{0,15}$');
ALTER TABLE public.tenant_branches ADD COLUMN taxonomy_code text NOT NULL DEFAULT ''
    CONSTRAINT tenant_branches_taxonomy CHECK (taxonomy_code ~ '^([0-9A-Z]{9}X)?$');
ALTER TABLE public.tenant_branches ADD COLUMN time_zone text NOT NULL DEFAULT ''
    CONSTRAINT tenant_branches_time_zone CHECK (length(time_zone) <= 64);
ALTER TABLE public.tenant_branches ADD COLUMN default_billing boolean NOT NULL DEFAULT false;
ALTER TABLE public.tenant_branches ADD COLUMN active boolean NOT NULL DEFAULT true;
ALTER TABLE public.tenant_branches ADD COLUMN legacy_id text;
ALTER TABLE public.tenant_branches ADD COLUMN source text;
CREATE UNIQUE INDEX tenant_branches_one_default_billing ON public.tenant_branches (tenant_id)
    WHERE default_billing;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
