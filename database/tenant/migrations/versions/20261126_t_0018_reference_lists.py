"""The lists of values move from Intake to the shared `reference` module (wave 1, step 1).

`intake_lists` becomes `reference_lists`. Each row gains `owner`, the module the list
belongs to; every row there today is Intake's. The primary key becomes (tenant_id, owner,
key), so two modules may have a list with the same key. `legacy_id` and `source` are kept
for loading the existing product's lists later; nothing writes them yet. The table is
renamed, not copied: only development data exists.

Revision ID: t_0018
Revises: t_0017
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0018"
down_revision: str | None = "t_0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_lists RENAME TO reference_lists;
ALTER TABLE public.reference_lists ADD COLUMN owner text NOT NULL DEFAULT 'intake';
ALTER TABLE public.reference_lists ALTER COLUMN owner DROP DEFAULT;
ALTER TABLE public.reference_lists DROP CONSTRAINT intake_lists_pkey;
ALTER TABLE public.reference_lists
    ADD CONSTRAINT reference_lists_pkey PRIMARY KEY (tenant_id, owner, key);
ALTER TABLE public.reference_lists ADD COLUMN legacy_id text;
ALTER TABLE public.reference_lists ADD COLUMN source text;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
