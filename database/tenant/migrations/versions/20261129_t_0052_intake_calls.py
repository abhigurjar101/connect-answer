"""Intake's Voice AI calls to patients and payers, and the client's call settings.

New table `intake_calls`: one row for each try of a call. The plain columns are the
purpose, the state, the review, the try number, the times, the provider's call id, the
script version, who it went to as shown (a payer's name and number, or a patient's number
with only the last four digits) and a fingerprint of the number for the daily limit. The
number dialled, the transcript, the recording reference, the values with their quotes, a
person's corrections and the times offered are patient data and are sealed together in
`sealed`.

New table `intake_call_settings`: the client's call purposes on or off, the hours, the
limits and the caller number id. No patient detail. Forward-only.

Revision ID: t_0052
Revises: t_0051
Create Date: 2026-11-29
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0052"
down_revision: str | None = "t_0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.intake_calls (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    case_id uuid NOT NULL,
    purpose text NOT NULL CONSTRAINT intake_calls_purpose
        CHECK (purpose IN ('patient_schedule', 'payer_benefits', 'payer_auth_status')),
    state text NOT NULL CONSTRAINT intake_calls_state
        CHECK (state IN ('queued', 'placed', 'answered', 'no_answer', 'failed', 'cancelled')),
    review text NOT NULL DEFAULT 'none' CONSTRAINT intake_calls_review
        CHECK (review IN ('none', 'open', 'applied', 'confirmed', 'corrected', 'discarded')),
    attempt integer NOT NULL,
    to_label text NOT NULL DEFAULT '',
    number_key text NOT NULL,
    script_version text NOT NULL,
    provider_call_id text NOT NULL DEFAULT '',
    outcome text NOT NULL DEFAULT '',
    due_at timestamptz,
    placed_at timestamptz,
    ended_at timestamptz,
    requested_by uuid,
    decided_by uuid,
    sealed bytea,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE INDEX intake_calls_case ON public.intake_calls (tenant_id, case_id);
CREATE INDEX intake_calls_active ON public.intake_calls (tenant_id, state);
CREATE INDEX intake_calls_number ON public.intake_calls (tenant_id, purpose, number_key, placed_at);

CREATE TABLE public.intake_call_settings (
    tenant_id uuid PRIMARY KEY,
    data jsonb NOT NULL DEFAULT '{}',
    updated_by uuid,
    updated_at timestamptz NOT NULL
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
