"""Each website a client signs in to is switched on or off per client, and the client
enters its own logins (owner decision of 1 December 2026).

- `intake_connections` gains `bonafide_on`, `mycgs_on` and `noridian_on` (Parachute's is
  the existing `parachute_on`). NULL means never chosen: Intake counts the website as on
  when the client already has a kept login or an approved robot for it (so nothing that
  works stops) and keeps that choice at its next pass; a new client starts off. The logins
  are in the secret store, so they cannot be read here: that is why the choice is settled
  by Intake and not by this migration.
- `intake_connections.site_logs` (JSON, by website): who last changed its login and when,
  and the last sign-in test's outcome, time, person and run. Never the login itself.
- `intake_browser_runs.trigger` may also be `login_test`: the sign-in test run on
  Connections → Logins, which runs only the sign-in steps.

Forward-only.

Revision ID: t_0059
Revises: t_0058
Create Date: 2026-12-01
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0059"
down_revision: str | None = "t_0058"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_connections
    ADD COLUMN bonafide_on boolean,
    ADD COLUMN mycgs_on boolean,
    ADD COLUMN noridian_on boolean,
    ADD COLUMN site_logs jsonb NOT NULL DEFAULT '{}';

ALTER TABLE public.intake_browser_runs DROP CONSTRAINT intake_browser_runs_trigger;
ALTER TABLE public.intake_browser_runs ADD CONSTRAINT intake_browser_runs_trigger
    CHECK (trigger IN ('case_step', 'person', 'test', 'login_test'));
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
