"""Terms and licence acceptance for the knowledge library's sources.

- `knowledge_terms_acceptances`: a named Connect Answer staff member accepted a source's
  terms of use (the Medicare Coverage Database shows a licence screen before its downloads)
  or recorded that a licence is held (AMA CPT). A source whose terms must be accepted is not
  fetched until there is an acceptance that was not withdrawn; CPT text is never kept
  without a recorded CPT licence. Withdrawing keeps the row, with who withdrew it and when.

Staff-only, like the other staff tables here it keeps row-level security (decision D20):
staff see and write every row; nobody else sees any.

Revision ID: cp_0014
Revises: cp_0013
Create Date: 2026-12-07
"""

from collections.abc import Sequence

from alembic import op

revision: str = "cp_0014"
down_revision: str | None = "cp_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STAFF = "current_setting('app.principal_kind', true) = 'staff'"

_SQL = f"""
CREATE TABLE public.knowledge_terms_acceptances (
    id uuid PRIMARY KEY,
    source_code varchar(40) NOT NULL
        CONSTRAINT knowledge_terms_source CHECK (source_code ~ '^[a-z][a-z0-9_]{{1,39}}$'),
    kind varchar(10) NOT NULL CONSTRAINT knowledge_terms_kind CHECK (kind IN ('terms', 'licence')),
    accepted_by uuid NOT NULL,
    accepted_by_name varchar(200) NOT NULL
        CONSTRAINT knowledge_terms_name CHECK (length(accepted_by_name) >= 1),
    accepted_at timestamptz NOT NULL,
    terms_note varchar(1000) NOT NULL DEFAULT '',
    withdrawn_by uuid,
    withdrawn_by_name varchar(200) NOT NULL DEFAULT '',
    withdrawn_at timestamptz,
    withdrawn_note varchar(1000) NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX knowledge_terms_one_current
    ON public.knowledge_terms_acceptances (source_code) WHERE withdrawn_at IS NULL;
CREATE INDEX knowledge_terms_source_idx
    ON public.knowledge_terms_acceptances (source_code, accepted_at DESC);

GRANT SELECT, INSERT, UPDATE ON public.knowledge_terms_acceptances TO connect_app;
ALTER TABLE public.knowledge_terms_acceptances ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.knowledge_terms_acceptances FORCE ROW LEVEL SECURITY;
CREATE POLICY knowledge_terms_select ON public.knowledge_terms_acceptances
    FOR SELECT USING ({_STAFF});
CREATE POLICY knowledge_terms_insert ON public.knowledge_terms_acceptances
    FOR INSERT WITH CHECK ({_STAFF});
CREATE POLICY knowledge_terms_update ON public.knowledge_terms_acceptances
    FOR UPDATE USING ({_STAFF}) WITH CHECK ({_STAFF});
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
