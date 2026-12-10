"""Healthcare Core readiness: parent and child branches, and provider exclusion checks.

Tenants (`modules/tenants`):

- `tenant_branches.parent_branch_id`: the branch this one reports under, for roll-up
  reports. Optional; a branch with none is a top branch. `parent_from` and `parent_until`
  are the days the link applies (both optional, inclusive). The application refuses a
  link that would make a loop; the database refuses a branch that is its own parent. A
  deleted parent leaves its children without one.

Directory (`modules/directory`):

- `directory_exclusion_checks`: each time a doctor was screened against a public exclusion
  list (OIG LEIE, later SAM.gov), with the day checked and the outcome: `no_match`,
  `possible_match` (a person reviews it), `not_checked` (the lookup failed; a person
  reviews it) and a person's own review (`confirmed`, `cleared`). Only added; the newest
  row is the doctor's status. A lookup never decides on its own that a doctor is excluded.
  `matches` holds the public list's own entries that matched (names, exclusion type and
  dates, never a birth date).

Revision ID: t_0091
Revises: t_0090
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0091"
down_revision: str | None = "t_0090"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.tenant_branches
    ADD COLUMN parent_branch_id uuid
        REFERENCES public.tenant_branches (id) ON DELETE SET NULL,
    ADD COLUMN parent_from date,
    ADD COLUMN parent_until date,
    ADD CONSTRAINT tenant_branches_not_own_parent CHECK (parent_branch_id IS NULL OR parent_branch_id <> id),
    ADD CONSTRAINT tenant_branches_parent_dates
        CHECK (parent_from IS NULL OR parent_until IS NULL OR parent_from <= parent_until);
CREATE INDEX tenant_branches_parent_idx
    ON public.tenant_branches (tenant_id, parent_branch_id) WHERE parent_branch_id IS NOT NULL;

CREATE TABLE public.directory_exclusion_checks (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    person_id uuid NOT NULL REFERENCES public.directory_people (id) ON DELETE CASCADE,
    list_source text NOT NULL
        CONSTRAINT directory_exclusion_checks_source CHECK (list_source IN ('oig_leie', 'sam')),
    outcome text NOT NULL
        CONSTRAINT directory_exclusion_checks_outcome CHECK (
            outcome IN ('no_match', 'possible_match', 'not_checked', 'confirmed', 'cleared')
        ),
    reason text NOT NULL DEFAULT '',
    matches jsonb NOT NULL DEFAULT '[]'::jsonb,
    list_date text NOT NULL DEFAULT '',
    checked_at timestamptz NOT NULL,
    checked_by uuid,
    review_item_id uuid,
    reviews_check_id uuid REFERENCES public.directory_exclusion_checks (id)
);
CREATE INDEX directory_exclusion_checks_person_idx
    ON public.directory_exclusion_checks (tenant_id, person_id, checked_at DESC);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
