"""A document record for any file: the new `documents` module (wave 1, step 7).

`documents_files` keeps one row per document: its kind, title, the record it belongs to as
a type and an id (no foreign key), its content type, size, page count, the storage key of
the version in force (the bytes stay in the object store), a SHA-256, when it was received
and by whom, whether it is active, `source` and `legacy_id`.

The file part of Intake's faxes moves here: each fax becomes a document with the fax's own
id, the kind "FAX", the owner (`intake_fax`, its id), its storage key, content type, page
count and version. `intake_faxes` stays as Intake's work item and gains `document_id`; its
file columns are dropped. Its other columns, the cases and the inbox keep pointing at the
fax as before.

`intake_fax_versions` becomes `documents_versions`, with `fax_id` and `other_fax_id`
renamed to `document_id` and `other_document_id`, its key, checks and index renamed, the
foreign keys to `intake_faxes` dropped and one to `documents_files` added. It gains the
size and SHA-256 of a version, and "upload" among the ways a version is made.
`documents_links` is new: one document may belong to more records.

The document category and type lists now belong to documents, so a client's saved values
for them move from the owner "intake" to "documents" in `reference_lists`. Only
development data exists.

Revision ID: t_0024
Revises: t_0023
Create Date: 2026-11-27
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0024"
down_revision: str | None = "t_0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FILES = """
CREATE TABLE public.documents_files (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    kind text NOT NULL,
    title text NOT NULL DEFAULT '',
    owner_type text NOT NULL,
    owner_id uuid NOT NULL,
    content_type text NOT NULL,
    storage_key text NOT NULL,
    size_bytes bigint CONSTRAINT documents_files_size CHECK (size_bytes IS NULL OR size_bytes >= 0),
    page_count integer NOT NULL DEFAULT 0,
    sha256 text NOT NULL DEFAULT '',
    version integer NOT NULL DEFAULT 1 CONSTRAINT documents_files_version CHECK (version >= 1),
    received_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    active boolean NOT NULL DEFAULT true,
    source text NOT NULL
        CONSTRAINT documents_files_source CHECK (source IN ('person', 'intake', 'legacy')),
    legacy_id text
);
CREATE INDEX documents_files_owner_idx
    ON public.documents_files (tenant_id, owner_type, owner_id, received_at DESC);

INSERT INTO public.documents_files (
    id, tenant_id, kind, title, owner_type, owner_id, content_type, storage_key, page_count,
    version, received_at, updated_at, source
)
SELECT id, tenant_id, 'FAX', 'Incoming fax', 'intake_fax', id, content_type, file_key,
       page_count, version, received_at, received_at, 'intake'
FROM public.intake_faxes;

ALTER TABLE public.intake_faxes ADD COLUMN document_id uuid;
UPDATE public.intake_faxes SET document_id = id;
ALTER TABLE public.intake_faxes
    ALTER COLUMN document_id SET NOT NULL,
    DROP COLUMN file_key,
    DROP COLUMN content_type,
    DROP COLUMN page_count,
    DROP COLUMN version;
"""

_VERSIONS = """
ALTER TABLE public.intake_fax_versions DROP CONSTRAINT intake_fax_versions_fax_id_fkey;
ALTER TABLE public.intake_fax_versions DROP CONSTRAINT intake_fax_versions_other_fax_id_fkey;
ALTER TABLE public.intake_fax_versions RENAME TO documents_versions;
ALTER TABLE public.documents_versions RENAME COLUMN fax_id TO document_id;
ALTER TABLE public.documents_versions RENAME COLUMN other_fax_id TO other_document_id;
ALTER TABLE public.documents_versions RENAME COLUMN file_key TO storage_key;
ALTER TABLE public.documents_versions
    RENAME CONSTRAINT intake_fax_versions_pkey TO documents_versions_pkey;
ALTER TABLE public.documents_versions
    RENAME CONSTRAINT intake_fax_versions_number TO documents_versions_number;
ALTER TABLE public.documents_versions DROP CONSTRAINT intake_fax_versions_action;
ALTER TABLE public.documents_versions ADD CONSTRAINT documents_versions_action
    CHECK (action IN ('received', 'upload', 'rotate', 'delete', 'split', 'split_off', 'merge',
                      'redact', 'undo'));
ALTER INDEX public.intake_fax_versions_tenant_idx RENAME TO documents_versions_tenant_idx;
ALTER TABLE public.documents_versions
    ADD COLUMN size_bytes bigint,
    ADD COLUMN sha256 text NOT NULL DEFAULT '',
    ADD CONSTRAINT documents_versions_document_fkey
        FOREIGN KEY (document_id) REFERENCES public.documents_files (id);

CREATE TABLE public.documents_links (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    document_id uuid NOT NULL REFERENCES public.documents_files (id),
    owner_type text NOT NULL,
    owner_id uuid NOT NULL,
    created_at timestamptz NOT NULL,
    created_by uuid,
    CONSTRAINT documents_links_unique UNIQUE (document_id, owner_type, owner_id)
);
CREATE INDEX documents_links_owner_idx
    ON public.documents_links (tenant_id, owner_type, owner_id);
"""

_LISTS = """
UPDATE public.reference_lists SET owner = 'documents'
    WHERE owner = 'intake' AND key IN ('document_category', 'document_type');
"""

_SQL = _FILES + _VERSIONS + _LISTS


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
