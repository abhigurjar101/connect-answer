"""Wave 2 checks (master prompt v4, workstream 15, checks part).

- `orders_safety_checklists`: one row an order with what the person who delivered or set up
  the equipment confirmed: the home checked for safety, the equipment set up and working,
  and the patient taught (with the topic codes). Each part keeps who confirmed it and when.
  Plain yes/no and codes; no clinical words.
- `rules_check_levels`: the level the Check Studio sets for a check no existing setting can
  hold: the revenue review checks (underpayments, revenue leakage, denial suggestions; off
  until a person switches one on) and "setup missing" (`healthcare_setup`, a warning by
  default for a medical organization). No row: the default.

Revision ID: t_0096
Revises: t_0095
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0096"
down_revision: str | None = "t_0095"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.orders_safety_checklists (
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    home_safety_checked boolean NOT NULL DEFAULT false,
    setup_completed boolean NOT NULL DEFAULT false,
    education_given boolean NOT NULL DEFAULT false,
    education_topics text[] NOT NULL DEFAULT '{}',
    note text NOT NULL DEFAULT '',
    home_safety_by uuid,
    home_safety_at timestamptz,
    setup_by uuid,
    setup_at timestamptz,
    education_by uuid,
    education_at timestamptz,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, order_id),
    CONSTRAINT orders_safety_checklists_topics CHECK (cardinality(education_topics) <= 12),
    CONSTRAINT orders_safety_checklists_education
        CHECK (education_given OR cardinality(education_topics) = 0)
);

CREATE TABLE public.rules_check_levels (
    tenant_id uuid NOT NULL,
    check_key text NOT NULL,
    severity text NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, check_key),
    CONSTRAINT rules_check_levels_severity
        CHECK (severity IN ('off', 'information', 'warning', 'error'))
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
