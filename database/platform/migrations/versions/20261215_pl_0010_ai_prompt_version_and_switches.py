"""AI governance (D45, D46): the prompt version on every model call, and switches that
turn one AI feature off.

- `ai_usage_call.prompt_version`: which version of the prompt made the call, beside the
  model and feature already kept. Empty for calls made before this, and for callers that
  do not pass one yet. A label only, never prompt text.
- `ai_feature_switch`: a row turns one feature off, for one organization or (no
  organization) for every organization. New work for that feature goes to a person;
  work already started finishes. Removing the row turns it back on. No screen sets it yet:
  until the staff route and its audit entry exist, staff add a row by hand (D46).

Revision ID: pl_0010
Revises: pl_0009
Create Date: 2026-12-15
"""

from collections.abc import Sequence

from alembic import op

revision: str = "pl_0010"
down_revision: str | None = "pl_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.ai_usage_call ADD COLUMN prompt_version varchar(64) NOT NULL DEFAULT '';

CREATE TABLE public.ai_feature_switch (
    id uuid PRIMARY KEY,
    feature varchar(64) NOT NULL CONSTRAINT ai_feature_switch_feature CHECK (feature <> ''),
    tenant_id uuid,
    reason varchar(500) NOT NULL DEFAULT '',
    switched_off_at timestamptz NOT NULL DEFAULT now(),
    switched_off_by varchar(200) NOT NULL DEFAULT ''
);
-- One row per feature and organization; NULLS NOT DISTINCT makes "every organization" one row too.
CREATE UNIQUE INDEX ai_feature_switch_once ON public.ai_feature_switch (feature, tenant_id)
    NULLS NOT DISTINCT;

GRANT SELECT, INSERT, DELETE ON public.ai_feature_switch TO connect_app;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
