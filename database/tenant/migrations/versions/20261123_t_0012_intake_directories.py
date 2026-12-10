"""Directories of doctors and facilities, and the payer list as a directory of insurance
providers.

Directory entries are business contacts, not patient data, so they are plain columns that
can be searched. An entry is never deleted: `active` is set to false, and the entry stays on
the orders it is on. `source` says whether a person added it or Intake did from a fax. An
NPI is unique within the organization when it is given.

Revision ID: t_0012
Revises: t_0011
Create Date: 2026-11-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0012"
down_revision: str | None = "t_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.intake_doctors (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    first_name text NOT NULL,
    last_name text NOT NULL,
    credential text NOT NULL DEFAULT '',
    npi text NOT NULL DEFAULT '' CONSTRAINT intake_doctors_npi CHECK (npi ~ '^([0-9]{10})?$'),
    specialty text NOT NULL DEFAULT '',
    phone text NOT NULL DEFAULT '',
    fax text NOT NULL DEFAULT '',
    email text NOT NULL DEFAULT '',
    line1 text NOT NULL DEFAULT '',
    line2 text NOT NULL DEFAULT '',
    city text NOT NULL DEFAULT '',
    state text NOT NULL DEFAULT '',
    zip text NOT NULL DEFAULT '',
    practice_name text NOT NULL DEFAULT '',
    notes text NOT NULL DEFAULT '',
    active boolean NOT NULL DEFAULT true,
    source text NOT NULL CONSTRAINT intake_doctors_source CHECK (source IN ('person', 'intake')),
    created_at timestamptz NOT NULL,
    created_by uuid,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);
CREATE UNIQUE INDEX intake_doctors_npi_unique ON public.intake_doctors (tenant_id, npi)
    WHERE npi <> '';
CREATE INDEX intake_doctors_name_idx ON public.intake_doctors (tenant_id, lower(last_name), lower(first_name));
CREATE INDEX intake_doctors_fax_idx ON public.intake_doctors (tenant_id, fax) WHERE fax <> '';
CREATE INDEX intake_doctors_phone_idx ON public.intake_doctors (tenant_id, phone) WHERE phone <> '';

CREATE TABLE public.intake_facilities (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL,
    kind text NOT NULL DEFAULT '',
    npi text NOT NULL DEFAULT '' CONSTRAINT intake_facilities_npi CHECK (npi ~ '^([0-9]{10})?$'),
    phone text NOT NULL DEFAULT '',
    fax text NOT NULL DEFAULT '',
    line1 text NOT NULL DEFAULT '',
    line2 text NOT NULL DEFAULT '',
    city text NOT NULL DEFAULT '',
    state text NOT NULL DEFAULT '',
    zip text NOT NULL DEFAULT '',
    notes text NOT NULL DEFAULT '',
    active boolean NOT NULL DEFAULT true,
    source text NOT NULL CONSTRAINT intake_facilities_source CHECK (source IN ('person', 'intake')),
    created_at timestamptz NOT NULL,
    created_by uuid,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);
CREATE UNIQUE INDEX intake_facilities_npi_unique ON public.intake_facilities (tenant_id, npi)
    WHERE npi <> '';
CREATE INDEX intake_facilities_name_idx ON public.intake_facilities (tenant_id, lower(name));
CREATE INDEX intake_facilities_fax_idx ON public.intake_facilities (tenant_id, fax) WHERE fax <> '';

ALTER TABLE public.intake_payers ADD COLUMN phone text NOT NULL DEFAULT '';
ALTER TABLE public.intake_payers ADD COLUMN fax text NOT NULL DEFAULT '';
ALTER TABLE public.intake_payers ADD COLUMN claims_address text NOT NULL DEFAULT '';
ALTER TABLE public.intake_payers ADD COLUMN website text NOT NULL DEFAULT '';
ALTER TABLE public.intake_payers ADD COLUMN notes text NOT NULL DEFAULT '';
ALTER TABLE public.intake_payers ADD COLUMN active boolean NOT NULL DEFAULT true;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
