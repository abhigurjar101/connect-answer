"""Page tools on a fax: every version of its file, and the links made by split and merge.

A page edit never changes a file. It writes a new one and adds a row to
`intake_fax_versions`; the fax points at the newest. Version 1 is the file as it arrived.
A fax split from another keeps `split_from`; a fax whose pages were added to another is
kept with the state `merged` and `merged_into`.

Revision ID: t_0011
Revises: t_0010
Create Date: 2026-11-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0011"
down_revision: str | None = "t_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_faxes DROP CONSTRAINT intake_faxes_state;
ALTER TABLE public.intake_faxes ADD CONSTRAINT intake_faxes_state
    CHECK (state IN ('received', 'sorted', 'failed', 'rejected', 'merged'));
ALTER TABLE public.intake_faxes ADD COLUMN version integer NOT NULL DEFAULT 1;
ALTER TABLE public.intake_faxes ADD COLUMN split_from uuid REFERENCES public.intake_faxes(id);
ALTER TABLE public.intake_faxes ADD COLUMN merged_into uuid REFERENCES public.intake_faxes(id);

CREATE TABLE public.intake_fax_versions (
    tenant_id uuid NOT NULL,
    fax_id uuid NOT NULL REFERENCES public.intake_faxes(id) ON DELETE CASCADE,
    number integer NOT NULL CONSTRAINT intake_fax_versions_number CHECK (number >= 1),
    action text NOT NULL CONSTRAINT intake_fax_versions_action
        CHECK (action IN ('received', 'rotate', 'delete', 'split', 'split_off', 'merge',
                          'redact', 'undo')),
    file_key text NOT NULL,
    content_type text NOT NULL,
    page_count integer NOT NULL DEFAULT 0,
    made_at timestamptz NOT NULL,
    made_by uuid,
    previous integer,
    restores integer,
    other_fax_id uuid REFERENCES public.intake_faxes(id),
    detail text NOT NULL DEFAULT '',
    PRIMARY KEY (fax_id, number)
);
CREATE INDEX intake_fax_versions_tenant_idx ON public.intake_fax_versions (tenant_id, fax_id);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
