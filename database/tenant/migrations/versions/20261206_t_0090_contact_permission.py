"""Contact permission (master prompt v4, workstream 4).

Contacts (`modules/contacts`):

- `contacts_consent_events`: each time a person agreed to, or withdrew from, contact on one
  channel (text, email, voice) for one purpose (care coordination, order updates,
  marketing, acquisition; `all` only for a withdrawal), with where it came from, the
  wording and its version, when, the evidence (a document id or a recording reference), the
  organization they agreed to hear from, the AI-voice and recording agreements for calls,
  and when and how it was revoked. The address it was given for is sealed. Never deleted;
  after it is added only the revocation columns are written, once, and the contact it names
  moves when two contacts are merged.
- `contacts_outbound_settings`: the organization's "outbound to people who did not ask",
  off until an administrator switches it on and confirms its own legal review (who, when,
  the wording version). The switch is also written to the audit log.

Messaging (`modules/messaging`):

- `messaging_messages.allowed_why`: for a message the consent gate let through, which
  consent or rule allowed it, in one line. Empty for every message before this revision
  and for one that was refused.
- `messaging_messages.consent_purpose`, `ai_voice`, `recorded`: what the sender asked of
  contact permission beyond the message's purpose, so a message sent again or after the
  quiet hours asks the same. Empty and false for every message before this revision.

Revision ID: t_0090
Revises: t_0089
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0090"
down_revision: str | None = "t_0089"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.contacts_consent_events (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    channel text NOT NULL
        CONSTRAINT contacts_consent_events_channel CHECK (channel IN ('text', 'email', 'voice')),
    purpose text NOT NULL
        CONSTRAINT contacts_consent_events_purpose CHECK (
            purpose IN ('care_coordination', 'order_updates', 'marketing', 'acquisition', 'all')
        ),
    action text NOT NULL
        CONSTRAINT contacts_consent_events_action CHECK (action IN ('given', 'revoked')),
    source text NOT NULL
        CONSTRAINT contacts_consent_events_source CHECK (
            source IN ('web_form', 'meta_lead_form', 'phone', 'paper', 'portal', 'import',
                       'text_reply', 'staff')
        ),
    given_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL,
    recorded_by uuid,
    wording_text text NOT NULL DEFAULT '',
    wording_version text NOT NULL DEFAULT '',
    evidence_document_id uuid,
    evidence_recording_ref text NOT NULL DEFAULT '',
    organization text NOT NULL DEFAULT '',
    address_sealed bytea,
    ai_disclosure boolean NOT NULL DEFAULT false,
    recording_consent boolean NOT NULL DEFAULT false,
    note text NOT NULL DEFAULT '',
    module text NOT NULL DEFAULT '',
    revoked_at timestamptz,
    revoked_how text NOT NULL DEFAULT '',
    revoked_by uuid,
    CONSTRAINT contacts_consent_events_all_revokes CHECK (purpose <> 'all' OR action = 'revoked'),
    CONSTRAINT contacts_consent_events_revoke_given CHECK (revoked_at IS NULL OR action = 'given'),
    CONSTRAINT contacts_consent_events_call_terms CHECK (
        channel = 'voice' OR (NOT ai_disclosure AND NOT recording_consent)
    )
);
CREATE INDEX contacts_consent_events_contact_idx
    ON public.contacts_consent_events (tenant_id, contact_id, channel, given_at DESC);

CREATE FUNCTION public.contacts_consent_events_kept() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'a consent event is never deleted';
    END IF;
    IF OLD.revoked_at IS NOT NULL AND (
        NEW.revoked_at IS DISTINCT FROM OLD.revoked_at
        OR NEW.revoked_how IS DISTINCT FROM OLD.revoked_how
        OR NEW.revoked_by IS DISTINCT FROM OLD.revoked_by
    ) THEN
        RAISE EXCEPTION 'a consent event is revoked once';
    END IF;
    IF (NEW.id, NEW.tenant_id, NEW.channel, NEW.purpose, NEW.action, NEW.source,
        NEW.given_at, NEW.recorded_at, NEW.recorded_by, NEW.wording_text,
        NEW.wording_version, NEW.evidence_document_id, NEW.evidence_recording_ref,
        NEW.organization, NEW.address_sealed, NEW.ai_disclosure, NEW.recording_consent,
        NEW.note, NEW.module)
       IS DISTINCT FROM
       (OLD.id, OLD.tenant_id, OLD.channel, OLD.purpose, OLD.action, OLD.source,
        OLD.given_at, OLD.recorded_at, OLD.recorded_by, OLD.wording_text,
        OLD.wording_version, OLD.evidence_document_id, OLD.evidence_recording_ref,
        OLD.organization, OLD.address_sealed, OLD.ai_disclosure, OLD.recording_consent,
        OLD.note, OLD.module) THEN
        RAISE EXCEPTION 'a consent event is not changed; record a new one';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER contacts_consent_events_kept
    BEFORE UPDATE OR DELETE ON public.contacts_consent_events
    FOR EACH ROW EXECUTE FUNCTION public.contacts_consent_events_kept();

CREATE TABLE public.contacts_outbound_settings (
    tenant_id uuid PRIMARY KEY,
    unasked_outbound boolean NOT NULL DEFAULT false,
    confirmed_by uuid,
    confirmed_by_email text NOT NULL DEFAULT '',
    confirmed_at timestamptz,
    wording_version text NOT NULL DEFAULT '',
    updated_by uuid,
    updated_at timestamptz,
    CONSTRAINT contacts_outbound_settings_confirmed CHECK (
        NOT unasked_outbound OR (confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL
                                 AND wording_version <> '')
    )
);

ALTER TABLE public.messaging_messages
    ADD COLUMN allowed_why text NOT NULL DEFAULT '',
    ADD COLUMN consent_purpose text NOT NULL DEFAULT '',
    ADD COLUMN ai_voice boolean NOT NULL DEFAULT false,
    ADD COLUMN recorded boolean NOT NULL DEFAULT false;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
