"""Notes, "Needs you" items and seen marks move to the new `workqueue` module, and tasks are
new (wave 1, step 9).

`intake_items`, Intake's "Needs you" items, becomes `workqueue_items`: `case_id` is
`record_id` with `record_type` "intake_case", `reason` is `kind`, `sub` is `raised_by` with
`raised_by_module` "intake", `stage` is `step`, `detail` is `summary`, `choices_sealed` is
`details_sealed`, `created_at` is `opened_at`, `resolved_at` and `resolved_by` are
`closed_at` and `closed_by`. New: a severity, `source` and `legacy_id`.

`intake_notes` becomes `workqueue_notes`: `case_id` is `record_id` with `record_type`
"intake_case". New: pinned, `updated_at` (the author's correction), `source`, `legacy_id`.

`intake_inbox_seen`, the marks of fax attachments already taken from a mailbox, becomes
`workqueue_seen`: `fax_id` is `record_id` with `record_type` "intake_fax". New: who saw it,
`source`, `legacy_id`. A person's mark that they saw an item is kept here too.

Their keys, checks and indexes are renamed; the foreign keys to `intake_cases` and
`intake_faxes` are dropped, as no module's table points into another's. The sealed values
stay bound to "intake_items" and "intake_notes", where they were first written, so rows
written before the move open unchanged.

`workqueue_tasks` and `workqueue_task_history` are new: a thing someone must do on any
record, with who did what and when.

The note type, reason, status and severity lists now belong to the work queue, so a
client's saved values for them move from the owner "intake" to "workqueue" in
`reference_lists`. The tables are renamed, not copied: only development data exists.

Revision ID: t_0026
Revises: t_0025
Create Date: 2026-11-28
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0026"
down_revision: str | None = "t_0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SOURCES = "('person', 'intake', 'legacy')"
_SEVERITIES = "('low', 'normal', 'high', 'urgent')"

_ITEMS = f"""
ALTER TABLE public.intake_items DROP CONSTRAINT IF EXISTS intake_items_case_id_fkey;
ALTER TABLE public.intake_items RENAME TO workqueue_items;
ALTER TABLE public.workqueue_items RENAME CONSTRAINT intake_items_pkey TO workqueue_items_pkey;
ALTER TABLE public.workqueue_items RENAME CONSTRAINT intake_items_state TO workqueue_items_state;
ALTER TABLE public.workqueue_items RENAME COLUMN case_id TO record_id;
ALTER TABLE public.workqueue_items RENAME COLUMN reason TO kind;
ALTER TABLE public.workqueue_items RENAME COLUMN sub TO raised_by;
ALTER TABLE public.workqueue_items RENAME COLUMN stage TO step;
ALTER TABLE public.workqueue_items RENAME COLUMN detail TO summary;
ALTER TABLE public.workqueue_items RENAME COLUMN choices_sealed TO details_sealed;
ALTER TABLE public.workqueue_items RENAME COLUMN created_at TO opened_at;
ALTER TABLE public.workqueue_items RENAME COLUMN resolved_at TO closed_at;
ALTER TABLE public.workqueue_items RENAME COLUMN resolved_by TO closed_by;
ALTER TABLE public.workqueue_items
    ADD COLUMN record_type text NOT NULL DEFAULT 'intake_case',
    ADD COLUMN raised_by_module text NOT NULL DEFAULT 'intake',
    ADD COLUMN severity text NOT NULL DEFAULT 'normal'
        CONSTRAINT workqueue_items_severity CHECK (severity IN {_SEVERITIES}),
    ADD COLUMN source text NOT NULL DEFAULT 'intake'
        CONSTRAINT workqueue_items_source CHECK (source IN {_SOURCES}),
    ADD COLUMN legacy_id text;
ALTER TABLE public.workqueue_items
    ALTER COLUMN record_type DROP DEFAULT,
    ALTER COLUMN raised_by_module DROP DEFAULT,
    ALTER COLUMN source DROP DEFAULT;
ALTER INDEX public.intake_items_open_idx RENAME TO workqueue_items_open_idx;
DROP INDEX public.intake_items_case_idx;
CREATE INDEX workqueue_items_record_idx
    ON public.workqueue_items (tenant_id, record_type, record_id);
CREATE INDEX workqueue_items_kind_idx
    ON public.workqueue_items (tenant_id, state, kind, severity);
"""

_NOTES = f"""
ALTER TABLE public.intake_notes DROP CONSTRAINT IF EXISTS intake_notes_case_id_fkey;
ALTER TABLE public.intake_notes RENAME TO workqueue_notes;
ALTER TABLE public.workqueue_notes RENAME CONSTRAINT intake_notes_pkey TO workqueue_notes_pkey;
ALTER TABLE public.workqueue_notes RENAME CONSTRAINT intake_notes_state TO workqueue_notes_state;
ALTER TABLE public.workqueue_notes RENAME COLUMN case_id TO record_id;
ALTER TABLE public.workqueue_notes
    ADD COLUMN record_type text NOT NULL DEFAULT 'intake_case',
    ADD COLUMN pinned boolean NOT NULL DEFAULT false,
    ADD COLUMN updated_at timestamptz,
    ADD COLUMN source text NOT NULL DEFAULT 'person'
        CONSTRAINT workqueue_notes_source CHECK (source IN {_SOURCES}),
    ADD COLUMN legacy_id text;
ALTER TABLE public.workqueue_notes
    ALTER COLUMN record_type DROP DEFAULT,
    ALTER COLUMN source DROP DEFAULT;
ALTER INDEX public.intake_notes_open_idx RENAME TO workqueue_notes_open_idx;
DROP INDEX public.intake_notes_case_idx;
CREATE INDEX workqueue_notes_record_idx
    ON public.workqueue_notes (tenant_id, record_type, record_id, created_at DESC);
"""

_SEEN = f"""
ALTER TABLE public.intake_inbox_seen DROP CONSTRAINT IF EXISTS intake_inbox_seen_fax_id_fkey;
ALTER TABLE public.intake_inbox_seen RENAME TO workqueue_seen;
ALTER TABLE public.workqueue_seen RENAME CONSTRAINT intake_inbox_seen_pkey TO workqueue_seen_pkey;
ALTER TABLE public.workqueue_seen RENAME COLUMN fax_id TO record_id;
ALTER TABLE public.workqueue_seen
    ADD COLUMN record_type text NOT NULL DEFAULT 'intake_fax',
    ADD COLUMN seen_by uuid,
    ADD COLUMN source text NOT NULL DEFAULT 'intake'
        CONSTRAINT workqueue_seen_source CHECK (source IN {_SOURCES}),
    ADD COLUMN legacy_id text;
ALTER TABLE public.workqueue_seen
    ALTER COLUMN record_type DROP DEFAULT,
    ALTER COLUMN source DROP DEFAULT;
"""

_TASKS = f"""
CREATE TABLE public.workqueue_tasks (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    title text NOT NULL,
    record_type text NOT NULL,
    record_id uuid NOT NULL,
    status text NOT NULL
        CONSTRAINT workqueue_tasks_status CHECK (status IN ('open', 'done', 'cancelled')),
    assigned_to uuid,
    due_on text NOT NULL DEFAULT '',
    priority text NOT NULL DEFAULT 'normal'
        CONSTRAINT workqueue_tasks_priority CHECK (priority IN {_SEVERITIES}),
    created_by uuid,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    done_at timestamptz,
    done_by uuid,
    source text NOT NULL CONSTRAINT workqueue_tasks_source CHECK (source IN {_SOURCES}),
    legacy_id text
);
CREATE INDEX workqueue_tasks_assigned_idx
    ON public.workqueue_tasks (tenant_id, status, assigned_to, due_on);
CREATE INDEX workqueue_tasks_record_idx
    ON public.workqueue_tasks (tenant_id, record_type, record_id);

CREATE TABLE public.workqueue_task_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    task_id uuid NOT NULL REFERENCES public.workqueue_tasks (id),
    at timestamptz NOT NULL,
    action text NOT NULL CONSTRAINT workqueue_task_history_action
        CHECK (action IN ('added', 'changed', 'assigned', 'done', 'cancelled', 'reopened')),
    by_user uuid,
    from_status text,
    to_status text,
    assigned_to uuid,
    reason text NOT NULL DEFAULT ''
);
CREATE INDEX workqueue_task_history_task_idx
    ON public.workqueue_task_history (tenant_id, task_id, at);
"""

_LISTS = """
UPDATE public.reference_lists SET owner = 'workqueue'
    WHERE owner = 'intake' AND key IN ('note_type', 'note_reason', 'note_status', 'note_severity');
"""

_SQL = _ITEMS + _NOTES + _SEEN + _TASKS + _LISTS


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
