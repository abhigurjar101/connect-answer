"""Intake keeps Medicare's LCDs as a reference beside the qualification rules.

New table `intake_lcd_references`: per organization, the newest version of each Medicare
Local Coverage Determination the weekly load of CMS's coverage database found (its id,
title, version, effective date, contractors, HCPCS codes and coverage text). Business
reference text, no patient data, so nothing is sealed. Base rule sets cite an LCD in their
body (kept by `rules`, no column); whether one is out of date is worked out from the two.
Forward-only.

Revision ID: t_0049
Revises: t_0048
Create Date: 2026-11-29
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0049"
down_revision: str | None = "t_0048"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.intake_lcd_references (
    tenant_id uuid NOT NULL,
    lcd_id text NOT NULL CONSTRAINT intake_lcd_references_id CHECK (lcd_id ~ '^L[0-9]{4,6}$'),
    title text NOT NULL DEFAULT '',
    version integer,
    effective text NOT NULL DEFAULT '',
    contractors jsonb NOT NULL DEFAULT '[]',
    hcpcs jsonb NOT NULL DEFAULT '[]',
    body text NOT NULL DEFAULT '',
    source text NOT NULL DEFAULT '',
    loaded_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, lcd_id)
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
