"""A "Needs you" item says what it asks of a person, who it is for, and when it lapses.

`workqueue_items` gains, all optional so every item raised before reads as it did:

- `actions`: what a person may do with it here (approve, reject, answer, review); empty is
  an item that is only settled, as before;
- `assigned_role` and `assigned_team_id`: a role of the organization or one of its teams,
  besides `assigned_to` (a person);
- `due_at`, when a person should have acted; `expires_at`, when the request lapses, and
  `on_expiry`, what happens then (escalate to urgent, withdraw, or keep); `expired_at`
  when it did;
- `response`, what the person did, and `answer_sealed`, their answer or reason, sealed
  like the item's details.

An item is never approved or rejected by the clock. Forward-only.

Revision ID: t_0076
Revises: t_0075
Create Date: 2026-12-02
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0076"
down_revision: str | None = "t_0075"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.workqueue_items
    ADD COLUMN actions text[] NOT NULL DEFAULT '{}',
    ADD COLUMN assigned_role text NOT NULL DEFAULT '',
    ADD COLUMN assigned_team_id uuid,
    ADD COLUMN due_at timestamptz,
    ADD COLUMN expires_at timestamptz,
    ADD COLUMN on_expiry text NOT NULL DEFAULT 'escalate',
    ADD COLUMN expired_at timestamptz,
    ADD COLUMN response text,
    ADD COLUMN answer_sealed bytea;

ALTER TABLE public.workqueue_items
    ADD CONSTRAINT workqueue_items_actions
        CHECK (actions <@ ARRAY['approve', 'reject', 'answer', 'review']::text[]),
    ADD CONSTRAINT workqueue_items_on_expiry
        CHECK (on_expiry IN ('escalate', 'withdraw', 'keep')),
    ADD CONSTRAINT workqueue_items_response
        CHECK (response IS NULL OR response = ANY (actions)),
    ADD CONSTRAINT workqueue_items_expiry_after_due
        CHECK (expires_at IS NULL OR due_at IS NULL OR expires_at >= due_at);

CREATE INDEX workqueue_items_lapsing_idx ON public.workqueue_items (tenant_id, expires_at)
    WHERE state = 'open' AND expired_at IS NULL AND expires_at IS NOT NULL;
CREATE INDEX workqueue_items_role_idx ON public.workqueue_items (tenant_id, assigned_role)
    WHERE state = 'open' AND assigned_role <> '';
CREATE INDEX workqueue_items_team_idx ON public.workqueue_items (tenant_id, assigned_team_id)
    WHERE state = 'open' AND assigned_team_id IS NOT NULL;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
