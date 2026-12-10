"""Intake learns from people: field checks and what is kept for learning and oversight.

New table `intake_field_checks`: one row for each field a person checked on an order
(confirmed or corrected, kept when the order was approved at review, or judged in an
audit). The plain columns are the field's name, the kind of document, the reading method,
the AI's confidence level and one right or wrong flag: the accuracy numbers use only those.
The values before and after and the words in front of the value on the page are patient
data and are sealed together in `detail_sealed`.

New table `intake_learning`: the client's quality settings, suggestions a person decided,
approved reader hints, anonymised test cases (text only), audits of orders done at
Automatic, weekly summaries and sales opportunities a person dismissed or started. `data`
holds no patient detail; anything that may (a test case, a note, a reason, a label) is
sealed in `sealed`. Forward-only.

Revision ID: t_0051
Revises: t_0050
Create Date: 2026-11-29
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0051"
down_revision: str | None = "t_0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.intake_field_checks (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    case_id uuid NOT NULL,
    fax_id uuid,
    at timestamptz NOT NULL,
    field text NOT NULL,
    document text NOT NULL,
    method text NOT NULL,
    level text CONSTRAINT intake_field_checks_level
        CHECK (level IS NULL OR level IN ('high', 'medium', 'low', 'confirmed')),
    is_right boolean NOT NULL,
    source text NOT NULL CONSTRAINT intake_field_checks_source
        CHECK (source IN ('review', 'approved', 'audit')),
    checked_by uuid,
    detail_sealed bytea
);
CREATE INDEX intake_field_checks_at ON public.intake_field_checks (tenant_id, at);

CREATE TABLE public.intake_learning (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT intake_learning_kind
        CHECK (kind IN ('settings', 'suggestion', 'reader_hint', 'golden_case', 'audit',
                        'summary', 'opportunity')),
    key text NOT NULL,
    state text NOT NULL CONSTRAINT intake_learning_state
        CHECK (state IN ('open', 'approved', 'dismissed', 'done', 'removed')),
    case_id uuid,
    decided_by uuid,
    data jsonb NOT NULL DEFAULT '{}',
    sealed bytea,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE INDEX intake_learning_kind_key ON public.intake_learning (tenant_id, kind, key);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
