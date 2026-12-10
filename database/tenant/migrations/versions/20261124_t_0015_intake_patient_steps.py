"""The patient's steps on the secure link, and the paperwork wording.

`intake_signatures` keeps one signed document per order: which document, a hash of the
exact text shown, the wording's version and when. The typed name, the drawn signature,
the text, the IP address and the browser are sealed in `record_sealed`. A row is never
changed or deleted: a trigger refuses both.

`intake_appointments` keeps the setup time a patient asked for. It is a request until a
person or a scheduling system confirms it. The time is a plain column so the slots
already taken can be counted; the delivery address is sealed.

`intake_payments` keeps the payment link made for an order through the payment port, and
its status. No card number ever reaches Connect Answer.

`intake_templates` now also holds the wording of the three documents a patient signs, on
the channel `document`.

Revision ID: t_0015
Revises: t_0014
Create Date: 2026-11-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0015"
down_revision: str | None = "t_0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_templates DROP CONSTRAINT intake_templates_channel;
ALTER TABLE public.intake_templates ADD CONSTRAINT intake_templates_channel
    CHECK (channel IN ('text', 'email', 'fax', 'document'));

CREATE TABLE public.intake_signatures (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    case_id uuid NOT NULL,
    document text NOT NULL CONSTRAINT intake_signatures_document CHECK (document IN (
        'assignment_of_benefits', 'privacy_notice', 'financial_responsibility'
    )),
    version_hash text NOT NULL,
    template_version integer NOT NULL DEFAULT 0,
    signed_at timestamptz NOT NULL,
    record_sealed bytea NOT NULL,
    CONSTRAINT intake_signatures_once UNIQUE (tenant_id, case_id, document)
);

CREATE FUNCTION public.intake_signatures_frozen() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'a signed document cannot be changed or deleted';
END;
$$;
CREATE TRIGGER intake_signatures_frozen BEFORE UPDATE OR DELETE ON public.intake_signatures
    FOR EACH ROW EXECUTE FUNCTION public.intake_signatures_frozen();

CREATE TABLE public.intake_appointments (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    case_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT intake_appointments_kind CHECK (kind IN ('home', 'clinic')),
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL,
    status text NOT NULL CONSTRAINT intake_appointments_status
        CHECK (status IN ('requested', 'confirmed', 'cancelled')),
    reminder boolean NOT NULL DEFAULT false,
    address_sealed bytea,
    requested_at timestamptz NOT NULL,
    decided_at timestamptz,
    decided_by uuid
);
CREATE INDEX intake_appointments_case_idx ON public.intake_appointments (tenant_id, case_id);
CREATE INDEX intake_appointments_time_idx ON public.intake_appointments (tenant_id, starts_at)
    WHERE status <> 'cancelled';

CREATE TABLE public.intake_payments (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    case_id uuid NOT NULL,
    amount_cents integer NOT NULL,
    status text NOT NULL CONSTRAINT intake_payments_status
        CHECK (status IN ('pending', 'paid', 'failed', 'expired')),
    session_id text NOT NULL DEFAULT '',
    url text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT intake_payments_once UNIQUE (tenant_id, case_id)
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
