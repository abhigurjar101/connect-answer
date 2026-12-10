"""Details on a prior authorization's log line, and payer matching signals.

- `coverage_authorization_log.details` (jsonb, default empty): for a submission a person
  logged by hand, the portal's name, the units or duration asked for, and the kinds of the
  documents that went with it; for a call with the payer, the day the payer asked to be
  called back. No patient data: kinds of documents only, never their words.
- `coverage_payers.states` and `coverage_payers.member_prefixes` (jsonb lists, default
  empty): the two-letter states a payer covers and the letters its member IDs start with
  (such as XQB). Signals when matching the payer written on a document. Business data.

Forward-only.

Revision ID: t_0055
Revises: t_0054
Create Date: 2026-11-30
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0055"
down_revision: str | None = "t_0054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.coverage_authorization_log
    ADD COLUMN details jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE public.coverage_payers
    ADD COLUMN states jsonb NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN member_prefixes jsonb NOT NULL DEFAULT '[]'::jsonb;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
