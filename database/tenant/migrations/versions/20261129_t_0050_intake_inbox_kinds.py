"""Intake's fax inbox: the email's cover note, and faxes set aside as a near copy.

On `intake_faxes`: `cover_sealed` keeps the subject and body of the email a fax came in,
sealed (a cover note may name a patient); `first_pages` is a fingerprint of the words on a
fax's first pages; `copy_of` names the earlier fax one looked like a copy of; and
`copy_cleared` is true once a person said it is not a copy. The state `copy` is added: a
fax set aside as a copy waits for a person and is never dropped. The kind of each document
is kept on the case (`intake_cases.kind`, plain text with no check), and each queue's name
and owner in Intake's settings, so neither needs a column. Forward-only.

Revision ID: t_0050
Revises: t_0049
Create Date: 2026-11-29
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0050"
down_revision: str | None = "t_0049"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_faxes DROP CONSTRAINT intake_faxes_state;
ALTER TABLE public.intake_faxes ADD CONSTRAINT intake_faxes_state
    CHECK (state IN ('received', 'sorted', 'failed', 'rejected', 'merged', 'copy'));
ALTER TABLE public.intake_faxes ADD COLUMN cover_sealed bytea;
ALTER TABLE public.intake_faxes ADD COLUMN first_pages text NOT NULL DEFAULT '';
ALTER TABLE public.intake_faxes ADD COLUMN copy_of uuid REFERENCES public.intake_faxes(id);
ALTER TABLE public.intake_faxes ADD COLUMN copy_cleared boolean NOT NULL DEFAULT false;
CREATE INDEX intake_faxes_first_pages
    ON public.intake_faxes (tenant_id, sender, first_pages, received_at)
    WHERE first_pages <> '';
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
