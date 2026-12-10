"""HCPCS Level II codes from CMS's quarterly file, as reference data (owner decision P30).

New table `reference_hcpcs_codes`: per organization, each HCPCS Level II code in force on
the effective date of the last CMS file loaded, with its short and long descriptions, its
pricing indicator (the Medicare payment category that decides rental months) and its
dates. Business reference text, no patient data, so nothing is sealed. Loaded by the
scheduler job `refresh-hcpcs-codes` or by hand, never on host start. Forward-only.

Revision ID: t_0057
Revises: t_0056
Create Date: 2026-12-01
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0057"
down_revision: str | None = "t_0056"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.reference_hcpcs_codes (
    tenant_id uuid NOT NULL,
    code text NOT NULL CONSTRAINT reference_hcpcs_codes_code CHECK (code ~ '^[A-Z][0-9]{4}$'),
    short_description text NOT NULL DEFAULT '',
    long_description text NOT NULL DEFAULT '',
    pricing_indicator text NOT NULL DEFAULT '',
    added_on date,
    effective_on date,
    terminated_on date,
    file_effective date NOT NULL,
    source text NOT NULL DEFAULT '',
    loaded_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, code)
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
