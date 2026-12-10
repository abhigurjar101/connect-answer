"""Final parity round: control-plane tables.

Each section below is written by one area of the final parity round. Every change is
additive. Forward-only.

Revision ID: cp_0009
Revises: cp_0008
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa  # noqa: F401
from alembic import op  # noqa: F401

revision: str = "cp_0009"
down_revision: str | None = "cp_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    _org_settings()
    _sso_and_api_accounts()
    _templates_and_mailboxes()
    _audit()
    _crm()
    _reporting()
    _workqueue()
    _workflows()
    _ai()
    _ai_agents()
    _loader()


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")


# --- org_settings: owned by the org_settings area; edit only this function ---
def _org_settings() -> None:
    pass


# --- sso_and_api_accounts: owned by the sso_and_api_accounts area; edit only this function ---
def _sso_and_api_accounts() -> None:
    pass


# --- templates_and_mailboxes: owned by the templates_and_mailboxes area; edit only this function ---
def _templates_and_mailboxes() -> None:
    pass


# --- audit: owned by the audit area; edit only this function ---
def _audit() -> None:
    pass


# --- crm: owned by the crm area; edit only this function ---
def _crm() -> None:
    pass


# --- reporting: owned by the reporting area; edit only this function ---
def _reporting() -> None:
    pass


# --- workqueue: owned by the workqueue area; edit only this function ---
def _workqueue() -> None:
    pass


# --- workflows: owned by the workflows area; edit only this function ---
def _workflows() -> None:
    pass


# --- ai: owned by the ai area; edit only this function ---
def _ai() -> None:
    pass


# --- ai_agents: owned by the ai_agents area; edit only this function ---
def _ai_agents() -> None:
    # The plan rows for the four AI agents (insurance, appointment, communication and
    # summary). Like Scribe, no listed price: Connect Answer switches each on per client in
    # the admin portal, and a subscription points at a plan. Row-level security is forced
    # with no insert policy, so lift the force for these inserts, inside this transaction.
    rows = (
        ("a2000000-0000-4000-8000-0000000000a1", "insurance_agent", "Insurance agent", 140),
        ("a2000000-0000-4000-8000-0000000000a2", "appointment_agent", "Appointment agent", 141),
        ("a2000000-0000-4000-8000-0000000000a3", "communication_agent", "Communication agent", 142),
        ("a2000000-0000-4000-8000-0000000000a4", "summary_agent", "Summary agent", 143),
    )
    op.execute(sa.text("ALTER TABLE public.billing_plans NO FORCE ROW LEVEL SECURITY"))
    for plan_id, key, name, sort in rows:
        op.execute(
            sa.text(
                "INSERT INTO public.billing_plans (id, key, name, description,"
                " monthly_price_cents, trial_days, sort, kind, updated_at)"
                " VALUES (CAST(:id AS uuid), :key, :name,"
                " 'AI agent that drafts for a person to approve. Switched on per client.',"
                " 0, 0, :sort, 'employee', now()) ON CONFLICT (key) DO NOTHING"
            ).bindparams(id=plan_id, key=key, name=name, sort=sort)
        )
    op.execute(sa.text("ALTER TABLE public.billing_plans FORCE ROW LEVEL SECURITY"))


# --- loader: owned by the loader area; edit only this function ---
def _loader() -> None:
    pass
