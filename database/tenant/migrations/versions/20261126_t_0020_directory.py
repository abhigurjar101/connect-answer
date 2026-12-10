"""Doctors and facilities move from Intake to the shared `directory` module (wave 1,
step 3).

`intake_doctors` becomes `directory_people` and `intake_facilities` becomes
`directory_places`; their keys, checks and indexes are renamed to match. Each gains
`legacy_id` for loading the existing product's entries later; `source` stays. The lists
the directory uses now belong to it, so a client's saved values for them move from the
owner "intake" to "directory" in `reference_lists`. Intake's cases and orders keep the
ids of the entries they use, with no foreign key between the modules. The tables are
renamed, not copied: only development data exists.

Revision ID: t_0020
Revises: t_0019
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0020"
down_revision: str | None = "t_0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
ALTER TABLE public.intake_doctors RENAME TO directory_people;
ALTER TABLE public.directory_people RENAME CONSTRAINT intake_doctors_pkey TO directory_people_pkey;
ALTER TABLE public.directory_people RENAME CONSTRAINT intake_doctors_npi TO directory_people_npi;
ALTER TABLE public.directory_people
    RENAME CONSTRAINT intake_doctors_source TO directory_people_source;
ALTER INDEX public.intake_doctors_npi_unique RENAME TO directory_people_npi_unique;
ALTER INDEX public.intake_doctors_name_idx RENAME TO directory_people_name_idx;
ALTER INDEX public.intake_doctors_fax_idx RENAME TO directory_people_fax_idx;
ALTER INDEX public.intake_doctors_phone_idx RENAME TO directory_people_phone_idx;
ALTER TABLE public.directory_people ADD COLUMN legacy_id text;

ALTER TABLE public.intake_facilities RENAME TO directory_places;
ALTER TABLE public.directory_places
    RENAME CONSTRAINT intake_facilities_pkey TO directory_places_pkey;
ALTER TABLE public.directory_places
    RENAME CONSTRAINT intake_facilities_npi TO directory_places_npi;
ALTER TABLE public.directory_places
    RENAME CONSTRAINT intake_facilities_source TO directory_places_source;
ALTER INDEX public.intake_facilities_npi_unique RENAME TO directory_places_npi_unique;
ALTER INDEX public.intake_facilities_name_idx RENAME TO directory_places_name_idx;
ALTER INDEX public.intake_facilities_fax_idx RENAME TO directory_places_fax_idx;
ALTER TABLE public.directory_places ADD COLUMN legacy_id text;

UPDATE public.reference_lists SET owner = 'directory'
    WHERE owner = 'intake'
      AND key IN ('speciality', 'doctor_contact_preference', 'doctor_status',
                  'referral_source', 'doctor_credential', 'facility_type');
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
