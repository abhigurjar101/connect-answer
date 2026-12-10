"""Sam's Phase 0: stuck sends, limited retries, and the sending days (owner decision of
1 December 2026, `AIDocs/04-Modules/outreach/campaigns-plan.md`).

`sales_sends`:
- status `unknown`: a send left in `sending` (the process stopped while the provider was
  being called) becomes `unknown` after 15 minutes, and the mailbox's Sent folder decides
  whether it went. It stays inside `sales_sends_once` (only `failed` is outside), so the
  same step is never sent twice while it is unknown.
- `header_id`: the `Message-ID` Sam puts on the message before calling the provider
  (Microsoft mailboxes), saved first, so a stuck send can be found in Sent Items by it.
- `checked_at`: when the Sent folder was last read for an `unknown` send.
- `sales_sends_open_idx`: the sweeper's look for `sending` and `unknown` rows.

`sales_send_tries`: failed tries of one step for one lead. After each refused message the
next try waits longer (15 minutes, then 1 hour); after 3 failures `stopped` is set and Sam
no longer tries that step for that lead. Failures before this revision are not counted.

`sales_agents.send_days`: the weekdays Sam may send by itself, Monday 0, comma-separated.
Monday to Friday for every organization, as before, until it chooses others.

No lead details are added. Forward-only.

Revision ID: t_0062
Revises: t_0061
Create Date: 2026-12-01
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0062"
down_revision: str | None = "t_0061"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.sales_sends DROP CONSTRAINT sales_sends_status;
ALTER TABLE public.sales_sends ADD CONSTRAINT sales_sends_status
    CHECK (status IN ('sending', 'sent', 'failed', 'skipped', 'unknown'));
ALTER TABLE public.sales_sends ADD COLUMN header_id text NOT NULL DEFAULT '';
ALTER TABLE public.sales_sends ADD COLUMN checked_at timestamptz;
CREATE INDEX sales_sends_open_idx ON public.sales_sends (tenant_id, created_at)
    WHERE status IN ('sending', 'unknown');

CREATE TABLE public.sales_send_tries (
    tenant_id uuid NOT NULL,
    lead_id uuid NOT NULL REFERENCES public.sales_leads (id) ON DELETE CASCADE,
    touch integer NOT NULL CONSTRAINT sales_send_tries_touch CHECK (touch >= 1),
    tries integer NOT NULL CONSTRAINT sales_send_tries_tries CHECK (tries >= 1),
    last_error text NOT NULL DEFAULT '',
    next_try_at timestamptz NOT NULL,
    stopped boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, lead_id, touch)
);

ALTER TABLE public.sales_agents ADD COLUMN send_days text NOT NULL DEFAULT '0,1,2,3,4'
    CONSTRAINT sales_agents_send_days CHECK (send_days ~ '^[0-6](,[0-6]){0,6}$');
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
