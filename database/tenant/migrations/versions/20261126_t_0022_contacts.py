"""Patients move from Intake to the shared `contacts` module (wave 1, step 5).

`intake_patients` becomes `contacts_people`, with its key and index renamed. A patient is
a contact (decision W1): the table keeps the sealed details, the name and birth date
fingerprints, and consent, and gains consent to calls, do-not-contact, active, source
(every row so far was added by the Intake employee), `legacy_id`, `merged_into` and who
added and changed it. The sealed values stay bound to "intake_patients", so rows written
before the move open unchanged.

The medical part goes to `contacts_patient_profiles`, one row per contact. The member id
fingerprint moves there now, so a patient is still found by member id; the sealed medical
fields of a row written before the move are still in its sealed details, and the code
moves them on that contact's next save. `contacts_links` joins a contact to its
responsible party, emergency contact, guardian or other; `contacts_merges` keeps each
merge with a sealed copy of the merged record. The social security number is not kept
(decision W6): there is no column for it.

Intake's cases, orders and opportunities keep the contact's id as `patient_id`; their
foreign keys to the old table are dropped, as no module's table points into another's.
The table is renamed, not copied: only development data exists.

Revision ID: t_0022
Revises: t_0021
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0022"
down_revision: str | None = "t_0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_orders DROP CONSTRAINT intake_orders_patient_id_fkey;
ALTER TABLE public.intake_cases DROP CONSTRAINT intake_cases_patient_id_fkey;
ALTER TABLE public.intake_opportunities DROP CONSTRAINT intake_opportunities_patient_id_fkey;

ALTER TABLE public.intake_patients RENAME TO contacts_people;
ALTER TABLE public.contacts_people RENAME CONSTRAINT intake_patients_pkey TO contacts_people_pkey;
ALTER INDEX public.intake_patients_dob_idx RENAME TO contacts_people_dob_idx;
ALTER TABLE public.contacts_people
    ADD COLUMN consent_call boolean NOT NULL DEFAULT false,
    ADD COLUMN do_not_contact boolean NOT NULL DEFAULT false,
    ADD COLUMN active boolean NOT NULL DEFAULT true,
    ADD COLUMN source text NOT NULL DEFAULT 'intake'
        CONSTRAINT contacts_people_source CHECK (source IN ('person', 'intake')),
    ADD COLUMN legacy_id text,
    ADD COLUMN merged_into uuid
        CONSTRAINT contacts_people_merged_into_fkey REFERENCES public.contacts_people(id),
    ADD COLUMN created_by uuid,
    ADD COLUMN updated_by uuid,
    ADD CONSTRAINT contacts_people_not_merged_into_itself CHECK (merged_into <> id);
ALTER TABLE public.contacts_people ALTER COLUMN source DROP DEFAULT;
CREATE INDEX contacts_people_recent_idx ON public.contacts_people (tenant_id, created_at DESC);
CREATE INDEX contacts_people_last_idx ON public.contacts_people (tenant_id, last_hash);

CREATE TABLE public.contacts_patient_profiles (
    contact_id uuid PRIMARY KEY REFERENCES public.contacts_people(id),
    tenant_id uuid NOT NULL,
    details_sealed bytea,
    member_hash bytea,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);
CREATE INDEX contacts_patient_profiles_member_idx
    ON public.contacts_patient_profiles (tenant_id, member_hash);
INSERT INTO public.contacts_patient_profiles (contact_id, tenant_id, member_hash, updated_at)
    SELECT id, tenant_id, member_hash, updated_at FROM public.contacts_people
    WHERE member_hash IS NOT NULL;
ALTER TABLE public.contacts_people DROP COLUMN member_hash;

CREATE TABLE public.contacts_links (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL REFERENCES public.contacts_people(id),
    linked_contact_id uuid NOT NULL REFERENCES public.contacts_people(id),
    kind text NOT NULL,
    notes text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    created_by uuid,
    CONSTRAINT contacts_links_not_self CHECK (contact_id <> linked_contact_id),
    CONSTRAINT contacts_links_unique UNIQUE (tenant_id, contact_id, linked_contact_id, kind)
);
CREATE INDEX contacts_links_linked_idx ON public.contacts_links (tenant_id, linked_contact_id);

CREATE TABLE public.contacts_merges (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    kept_id uuid NOT NULL REFERENCES public.contacts_people(id),
    merged_id uuid NOT NULL REFERENCES public.contacts_people(id),
    merged_by uuid NOT NULL,
    merged_at timestamptz NOT NULL,
    snapshot_sealed bytea NOT NULL,
    CONSTRAINT contacts_merges_not_self CHECK (kept_id <> merged_id)
);
CREATE INDEX contacts_merges_kept_idx ON public.contacts_merges (tenant_id, kept_id);
CREATE INDEX contacts_merges_merged_idx ON public.contacts_merges (tenant_id, merged_id);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
