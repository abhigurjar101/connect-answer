"""Templates and messages move to the new `messaging` module (wave 2, step 1).

`intake_templates` becomes `messaging_templates`: `kind` is `key`, and `owner` names the
module whose template it is, so each module registers its own; existing rows get the owner
"intake". New: `source` and `legacy_id`. The key now spans the owner.

`intake_messages` becomes `messaging_messages`: `case_id` is `record_id` with `record_type`
"intake_case", `kind` is `template_key`, `send_at` is `not_before`, `provider_id` is
`provider_ref`, `scheduled_by` is `sent_by`. New: the direction (out or in), the contact
(no key: contacts keeps them; filled from the case's patient for a patient message), the
sealed address with a keyed fingerprint to match a reply, the sealed words (kept only when
the sender asks; Intake never kept any, so no row has them), the purpose (transactional,
care or marketing), the module and the AI employee that sent it, `source` and `legacy_id`.
The statuses gain `blocked` (refused by the consent gate) and `received` (a reply), the
channels `voice`, the audiences `contact`. The foreign key to `intake_cases` is dropped, as
no module's table points into another's.

`messaging_attempts` is new: each status a message took, with the provider's reference and
the reason. Every message on file gets one row with its present status.
`messaging_settings` is new: a client's quiet hours, 21:00 to 08:00 until they change them.

The tables are renamed, not copied: only development data exists.

Revision ID: t_0027
Revises: t_0026
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0027"
down_revision: str | None = "t_0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUSES = (
    "('scheduled', 'queued', 'sent', 'delivered', 'failed', 'not_connected', 'held',"
    " 'no_consent', 'cancelled', 'blocked', 'received')"
)

_TEMPLATES = """
ALTER TABLE public.intake_templates RENAME TO messaging_templates;
ALTER TABLE public.messaging_templates DROP CONSTRAINT intake_templates_pkey;
ALTER TABLE public.messaging_templates DROP CONSTRAINT intake_templates_channel;
ALTER TABLE public.messaging_templates RENAME COLUMN kind TO key;
ALTER TABLE public.messaging_templates
    ADD COLUMN owner text NOT NULL DEFAULT 'intake',
    ADD COLUMN source text NOT NULL DEFAULT 'person'
        CONSTRAINT messaging_templates_source CHECK (source IN ('person', 'intake', 'legacy')),
    ADD COLUMN legacy_id text;
ALTER TABLE public.messaging_templates
    ALTER COLUMN owner DROP DEFAULT,
    ALTER COLUMN source DROP DEFAULT;
ALTER TABLE public.messaging_templates
    ADD CONSTRAINT messaging_templates_pkey PRIMARY KEY (tenant_id, owner, key, channel),
    ADD CONSTRAINT messaging_templates_channel
        CHECK (channel IN ('text', 'email', 'fax', 'document', 'voice'));
"""

_MESSAGES = f"""
ALTER TABLE public.intake_messages DROP CONSTRAINT IF EXISTS intake_messages_case_fk;
ALTER TABLE public.intake_messages RENAME TO messaging_messages;
ALTER TABLE public.messaging_messages
    RENAME CONSTRAINT intake_messages_pkey TO messaging_messages_pkey;
ALTER TABLE public.messaging_messages
    DROP CONSTRAINT intake_messages_audience,
    DROP CONSTRAINT intake_messages_channel,
    DROP CONSTRAINT intake_messages_status;
ALTER TABLE public.messaging_messages RENAME COLUMN case_id TO record_id;
ALTER TABLE public.messaging_messages RENAME COLUMN kind TO template_key;
ALTER TABLE public.messaging_messages RENAME COLUMN send_at TO not_before;
ALTER TABLE public.messaging_messages RENAME COLUMN provider_id TO provider_ref;
ALTER TABLE public.messaging_messages RENAME COLUMN scheduled_by TO sent_by;
ALTER TABLE public.messaging_messages ALTER COLUMN record_id DROP NOT NULL;
ALTER TABLE public.messaging_messages
    ADD COLUMN direction text NOT NULL DEFAULT 'out'
        CONSTRAINT messaging_messages_direction CHECK (direction IN ('out', 'in')),
    ADD COLUMN record_type text NOT NULL DEFAULT '',
    ADD COLUMN contact_id uuid,
    ADD COLUMN address_sealed bytea,
    ADD COLUMN address_hash bytea,
    ADD COLUMN body_sealed bytea,
    ADD COLUMN purpose text NOT NULL DEFAULT 'care'
        CONSTRAINT messaging_messages_purpose
        CHECK (purpose IN ('transactional', 'care', 'marketing')),
    ADD COLUMN module text NOT NULL DEFAULT '',
    ADD COLUMN employee text NOT NULL DEFAULT '',
    ADD COLUMN source text NOT NULL DEFAULT 'intake'
        CONSTRAINT messaging_messages_source
        CHECK (source IN ('person', 'intake', 'legacy', 'messaging')),
    ADD COLUMN legacy_id text;
UPDATE public.messaging_messages
    SET record_type = 'intake_case',
        module = 'intake',
        purpose = CASE
            WHEN audience <> 'patient' OR template_key = 'setup_confirmed' THEN 'transactional'
            ELSE 'care'
        END;
UPDATE public.messaging_messages AS m SET contact_id = c.patient_id
    FROM public.intake_cases AS c
    WHERE c.id = m.record_id AND c.tenant_id = m.tenant_id AND m.audience = 'patient';
ALTER TABLE public.messaging_messages
    ALTER COLUMN purpose DROP DEFAULT,
    ALTER COLUMN module DROP DEFAULT,
    ALTER COLUMN source DROP DEFAULT;
ALTER TABLE public.messaging_messages
    ADD CONSTRAINT messaging_messages_audience
        CHECK (audience IN ('doctor', 'patient', 'payer', 'contact')),
    ADD CONSTRAINT messaging_messages_channel
        CHECK (channel IN ('text', 'email', 'fax', 'portal', 'voice')),
    ADD CONSTRAINT messaging_messages_status CHECK (status IN {_STATUSES}),
    ADD CONSTRAINT messaging_messages_record CHECK ((record_type = '') = (record_id IS NULL));
DROP INDEX public.intake_messages_case_idx;
DROP INDEX public.intake_messages_kind_idx;
ALTER INDEX public.intake_messages_due_idx RENAME TO messaging_messages_due_idx;
ALTER INDEX public.intake_messages_provider_idx RENAME TO messaging_messages_provider_idx;
CREATE INDEX messaging_messages_record_idx
    ON public.messaging_messages (tenant_id, record_type, record_id, created_at DESC)
    WHERE record_id IS NOT NULL;
CREATE INDEX messaging_messages_template_idx
    ON public.messaging_messages (tenant_id, module, template_key, created_at DESC);
CREATE INDEX messaging_messages_contact_idx
    ON public.messaging_messages (tenant_id, contact_id, created_at DESC)
    WHERE contact_id IS NOT NULL;
CREATE INDEX messaging_messages_address_idx
    ON public.messaging_messages (tenant_id, address_hash)
    WHERE address_hash IS NOT NULL;
"""

_ATTEMPTS = f"""
CREATE TABLE public.messaging_attempts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    message_id uuid NOT NULL REFERENCES public.messaging_messages (id),
    at timestamptz NOT NULL,
    status text NOT NULL CONSTRAINT messaging_attempts_status CHECK (status IN {_STATUSES}),
    provider_ref text NOT NULL DEFAULT '',
    problem text NOT NULL DEFAULT '',
    by_user uuid
);
CREATE INDEX messaging_attempts_message_idx
    ON public.messaging_attempts (tenant_id, message_id, at);
INSERT INTO public.messaging_attempts
    (id, tenant_id, message_id, at, status, provider_ref, problem, by_user)
    SELECT gen_random_uuid(), tenant_id, id, coalesce(sent_at, created_at), status,
        provider_ref, problem, sent_by
    FROM public.messaging_messages;
"""

_SETTINGS = """
CREATE TABLE public.messaging_settings (
    tenant_id uuid PRIMARY KEY,
    quiet_start text NOT NULL DEFAULT '21:00'
        CONSTRAINT messaging_settings_start CHECK (quiet_start ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'),
    quiet_end text NOT NULL DEFAULT '08:00'
        CONSTRAINT messaging_settings_end CHECK (quiet_end ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'),
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT messaging_settings_window CHECK (quiet_start <> quiet_end)
);
"""

_SQL = _TEMPLATES + _MESSAGES + _ATTEMPTS + _SETTINGS


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
