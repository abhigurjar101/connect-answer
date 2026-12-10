"""Prior authorization in depth.

`intake_authorizations` keeps every authorization request of an order: the first request,
a resubmission, an appeal and a renewal are each a row. A resubmission or an appeal names
the denied row it answers in `linked_to`. The payer's denial reason, what it asked for and
any clinical text are sealed in `words_sealed`. Dates are ISO text, like the order's own
authorization end date, which stays and is filled from the newest approval.

`intake_authorization_log` keeps every attempt to submit or check, and every call with the
payer. The name of the payer's staff member is a business contact, in plain text; the
person's note is sealed.

`intake_payers` gains the fax number for authorizations and the days a payer allows for an
appeal.

Revision ID: t_0016
Revises: t_0015
Create Date: 2026-11-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0016"
down_revision: str | None = "t_0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_payers
    ADD COLUMN auth_fax text NOT NULL DEFAULT '',
    ADD COLUMN appeal_days integer NOT NULL DEFAULT 60
        CONSTRAINT intake_payers_appeal_days CHECK (appeal_days BETWEEN 1 AND 365);

CREATE TABLE public.intake_authorizations (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    case_id uuid NOT NULL,
    order_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT intake_authorizations_kind
        CHECK (kind IN ('first', 'resubmission', 'appeal', 'renewal')),
    linked_to uuid REFERENCES public.intake_authorizations (id),
    payer_id text NOT NULL DEFAULT '',
    payer_name text NOT NULL DEFAULT '',
    channel text NOT NULL CONSTRAINT intake_authorizations_channel
        CHECK (channel IN ('portal', 'fax', 'phone')),
    status text NOT NULL CONSTRAINT intake_authorizations_status CHECK (status IN (
        'drafted', 'submitted', 'pending', 'approved', 'denied', 'more_info', 'cancelled'
    )),
    reference text NOT NULL DEFAULT '',
    number text NOT NULL DEFAULT '',
    submitted_at timestamptz,
    decided_on text NOT NULL DEFAULT '',
    starts text NOT NULL DEFAULT '',
    ends text NOT NULL DEFAULT '',
    units integer CONSTRAINT intake_authorizations_units CHECK (units IS NULL OR units > 0),
    appeal_by text NOT NULL DEFAULT '',
    checks integer NOT NULL DEFAULT 0,
    next_check timestamptz,
    asked_doctor_at timestamptz,
    reply_filed boolean NOT NULL DEFAULT false,
    words_sealed bytea,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE INDEX intake_authorizations_case_idx ON public.intake_authorizations (tenant_id, case_id);
CREATE INDEX intake_authorizations_approved_idx ON public.intake_authorizations (tenant_id)
    WHERE status = 'approved';

CREATE TABLE public.intake_authorization_log (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    case_id uuid NOT NULL,
    authorization_id uuid NOT NULL REFERENCES public.intake_authorizations (id),
    at timestamptz NOT NULL,
    channel text NOT NULL CONSTRAINT intake_authorization_log_channel
        CHECK (channel IN ('portal', 'fax', 'phone')),
    action text NOT NULL CONSTRAINT intake_authorization_log_action CHECK (action IN (
        'submitted', 'checked', 'call', 'fax_sent', 'recorded', 'doctor_asked', 'held'
    )),
    result text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT '',
    reference text NOT NULL DEFAULT '',
    contact text NOT NULL DEFAULT '',
    by_user uuid,
    note_sealed bytea
);
CREATE INDEX intake_authorization_log_case_idx
    ON public.intake_authorization_log (tenant_id, case_id, at);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
