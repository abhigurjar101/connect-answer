"""Intake's fax route and Parachute, and coverage checked before a resupply order.

- `intake_faxes.source` may now also be `fax` (a fax vendor: eFax, Faxage) and `parachute`
  (an order pulled from Parachute Health).
- New table `intake_connections`: one row per organization. The fax route (`mailbox`,
  `efax`, `faxage`), when a vendor route was chosen, Parachute on or off, the feed's cursor
  and the last pull's counts and problem in plain words. No patient data; the vendors'
  accounts and the Parachute login are in the secret store.
- New table `resupply_settings` (owned by `resupply`): whether coverage is checked before a
  confirmed cycle's order is made (`default`, `on`, `off`).
- New table `resupply_release_checks` (owned by `resupply`): each cycle's latest check
  before its order: released, held or released by a person, the coverage outcome, the
  reason in our own words, the payer's id and the id of the check kept by `coverage`.

Forward-only.

Revision ID: t_0054
Revises: t_0053
Create Date: 2026-11-29
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0054"
down_revision: str | None = "t_0053"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_faxes DROP CONSTRAINT intake_faxes_source;
ALTER TABLE public.intake_faxes ADD CONSTRAINT intake_faxes_source
    CHECK (source IN ('email', 'upload', 'fax', 'parachute'));

CREATE TABLE public.intake_connections (
    tenant_id uuid PRIMARY KEY,
    fax_route text NOT NULL CONSTRAINT intake_connections_fax_route
        CHECK (fax_route IN ('mailbox', 'efax', 'faxage')),
    fax_started_at timestamptz,
    parachute_on boolean NOT NULL DEFAULT false,
    parachute_cursor text NOT NULL DEFAULT '',
    last_pull_at timestamptz,
    last_pull_taken integer NOT NULL DEFAULT 0,
    last_pull_waiting integer NOT NULL DEFAULT 0,
    last_problem text NOT NULL DEFAULT '',
    updated_by uuid,
    updated_at timestamptz
);

CREATE TABLE public.resupply_settings (
    tenant_id uuid PRIMARY KEY,
    check_coverage text NOT NULL CONSTRAINT resupply_settings_check_coverage
        CHECK (check_coverage IN ('default', 'on', 'off')),
    updated_by uuid,
    updated_at timestamptz
);

CREATE TABLE public.resupply_release_checks (
    cycle_id uuid PRIMARY KEY REFERENCES public.resupply_cycles (id),
    tenant_id uuid NOT NULL,
    enrolment_id uuid NOT NULL,
    checked_at timestamptz NOT NULL,
    outcome text NOT NULL CONSTRAINT resupply_release_checks_outcome
        CHECK (outcome IN ('released', 'held', 'overridden')),
    coverage text NOT NULL CONSTRAINT resupply_release_checks_coverage
        CHECK (coverage IN ('active', 'inactive', 'not_found', 'pending', 'needs_person',
                            'not_connected', 'failed', 'skipped')),
    reason text NOT NULL DEFAULT '',
    payer_id text NOT NULL DEFAULT '',
    check_id uuid,
    by_user uuid
);
CREATE INDEX resupply_release_checks_enrolment
    ON public.resupply_release_checks (tenant_id, enrolment_id, checked_at DESC);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
