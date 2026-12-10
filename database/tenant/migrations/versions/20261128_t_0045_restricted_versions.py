"""A version superseded by a redaction is restricted.

`documents_versions.superseded_by_redaction` says that a later version of the same document
is a redaction, so this version still shows what the redaction painted over. Listing a
document's versions still shows it (its number and date, marked restricted); its bytes and
its page pictures need `documents.originals.see`. The redaction sets it, in `documents`.

Backfill: the versions already kept say which version is a redaction (`action` is
`redact`), so every earlier version of the same document is marked. History tells exactly,
so nothing is guessed. A version is otherwise never changed. Forward-only.

Revision ID: t_0045
Revises: t_0044
Create Date: 2026-11-28
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0045"
down_revision: str | None = "t_0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.documents_versions
    ADD COLUMN superseded_by_redaction boolean NOT NULL DEFAULT false;

UPDATE public.documents_versions AS kept
SET superseded_by_redaction = true
WHERE EXISTS (
    SELECT 1 FROM public.documents_versions AS redaction
    WHERE redaction.tenant_id = kept.tenant_id
      AND redaction.document_id = kept.document_id
      AND redaction.action = 'redact'
      AND redaction.number > kept.number
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
