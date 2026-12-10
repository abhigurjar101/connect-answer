"""Scheduling (wave 3, step 1): Intake's setup times move to the new `scheduling` module,
which adds resources, working hours, holidays and time off, appointment types and settings.

`intake_appointments` becomes `scheduling_appointments`: `case_id` is `record_id` with
`record_type` "intake_case", `kind` is `mode` (a home visit is a `delivery`, the clinic is
`in_person`) with the purpose "setup", `requested_at` is `created_at`, and a confirmed setup
stays `confirmed`. Each row takes its order and contact from its Intake case, the time zone
America/New_York (Intake's default), `booked_origin` "public_link" (the patient's link) by
the module "intake", `notify` false (Intake sends its own messages) and `source` "intake".
Its address stays sealed, bound to "intake_appointments" as before. Its foreign key to
`intake_cases` is dropped, as no module's table points into another's. Each moved row gets one
history line, from nothing to its status. New: the order, the contact, the type, the
branch, the resource and the seat it holds, the end of its hold, who booked it and how,
the appointment it was rescheduled from and to, when a reminder went and when it was
flagged, `source` and `legacy_id`.

The database refuses double booking: an exclusion constraint (`btree_gist`) refuses two
holds on one seat of one resource at overlapping times, and a trigger refuses a seat past
the resource's capacity. Cancelling or rescheduling clears the hold.

New: `scheduling_resources` (a person, vehicle, room or team of a branch, with its
capacity), `scheduling_hours` (a week of working stretches of a resource or a branch),
`scheduling_blocks` (holidays and time off), `scheduling_types` (length, buffer, resource
kinds, mode), `scheduling_appointment_history` and `scheduling_settings`.

`workqueue_items` may now be raised by scheduling (`source` "scheduling"). The table is
renamed, not copied: only development data exists.

Revision ID: t_0031
Revises: t_0030
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0031"
down_revision: str | None = "t_0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUSES = (
    "('requested', 'booked', 'confirmed', 'en_route', 'done', 'cancelled', 'no_show',"
    " 'rescheduled')"
)
_MODES = "('in_person', 'delivery', 'phone', 'video')"
_ORIGINS = "('person', 'employee', 'public_link', 'system')"

_SQL = f"""
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE public.scheduling_resources (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL,
    kind text NOT NULL
        CONSTRAINT scheduling_resources_kind CHECK (kind IN ('person', 'vehicle', 'room', 'team')),
    branch_id uuid,
    capacity integer NOT NULL DEFAULT 1
        CONSTRAINT scheduling_resources_capacity CHECK (capacity BETWEEN 1 AND 100),
    user_id uuid,
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    source text NOT NULL
        CONSTRAINT scheduling_resources_source CHECK (source IN ('person', 'legacy')),
    legacy_id text
);
CREATE INDEX scheduling_resources_branch_idx
    ON public.scheduling_resources (tenant_id, branch_id, active, name);

CREATE TABLE public.scheduling_hours (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    owner_kind text NOT NULL
        CONSTRAINT scheduling_hours_owner CHECK (owner_kind IN ('resource', 'branch')),
    owner_id uuid NOT NULL,
    weekday smallint NOT NULL CONSTRAINT scheduling_hours_weekday CHECK (weekday BETWEEN 0 AND 6),
    starts time NOT NULL,
    ends time NOT NULL,
    CONSTRAINT scheduling_hours_order CHECK (starts < ends)
);
CREATE INDEX scheduling_hours_owner_idx
    ON public.scheduling_hours (tenant_id, owner_kind, owner_id, weekday, starts);

CREATE TABLE public.scheduling_blocks (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT scheduling_blocks_kind CHECK (kind IN ('holiday', 'time_off')),
    branch_id uuid,
    resource_id uuid REFERENCES public.scheduling_resources (id),
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL,
    reason text NOT NULL DEFAULT '',
    active boolean NOT NULL DEFAULT true,
    created_by uuid,
    created_at timestamptz NOT NULL,
    removed_at timestamptz,
    removed_by uuid,
    source text NOT NULL
        CONSTRAINT scheduling_blocks_source CHECK (source IN ('person', 'legacy')),
    legacy_id text,
    CONSTRAINT scheduling_blocks_order CHECK (starts_at < ends_at),
    CONSTRAINT scheduling_blocks_resource
        CHECK ((kind = 'time_off') = (resource_id IS NOT NULL)),
    CONSTRAINT scheduling_blocks_removed CHECK (active = (removed_at IS NULL))
);
CREATE INDEX scheduling_blocks_time_idx
    ON public.scheduling_blocks (tenant_id, starts_at, ends_at) WHERE active;

CREATE TABLE public.scheduling_types (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    minutes integer NOT NULL CONSTRAINT scheduling_types_minutes CHECK (minutes BETWEEN 5 AND 1440),
    buffer_minutes integer NOT NULL DEFAULT 0
        CONSTRAINT scheduling_types_buffer CHECK (buffer_minutes BETWEEN 0 AND 480),
    resource_kinds text[] NOT NULL,
    mode text NOT NULL CONSTRAINT scheduling_types_mode CHECK (mode IN {_MODES}),
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    source text NOT NULL
        CONSTRAINT scheduling_types_source CHECK (source IN ('person', 'legacy')),
    legacy_id text,
    CONSTRAINT scheduling_types_code_unique UNIQUE (tenant_id, code)
);

ALTER TABLE public.intake_appointments DROP CONSTRAINT IF EXISTS intake_appointments_case_fk;
ALTER TABLE public.intake_appointments RENAME TO scheduling_appointments;
ALTER TABLE public.scheduling_appointments
    RENAME CONSTRAINT intake_appointments_pkey TO scheduling_appointments_pkey;
ALTER TABLE public.scheduling_appointments DROP CONSTRAINT intake_appointments_kind;
ALTER TABLE public.scheduling_appointments DROP CONSTRAINT intake_appointments_status;
ALTER TABLE public.scheduling_appointments RENAME COLUMN case_id TO record_id;
ALTER TABLE public.scheduling_appointments RENAME COLUMN kind TO mode;
ALTER TABLE public.scheduling_appointments RENAME COLUMN requested_at TO created_at;
ALTER TABLE public.scheduling_appointments
    ADD COLUMN record_type text NOT NULL DEFAULT 'intake_case',
    ADD COLUMN order_id uuid,
    ADD COLUMN contact_id uuid,
    ADD COLUMN type_id uuid REFERENCES public.scheduling_types (id),
    ADD COLUMN purpose text NOT NULL DEFAULT '',
    ADD COLUMN branch_id uuid,
    ADD COLUMN resource_id uuid REFERENCES public.scheduling_resources (id),
    ADD COLUMN seat smallint CONSTRAINT scheduling_appointments_seat CHECK (seat >= 1),
    ADD COLUMN held_until timestamptz,
    ADD COLUMN time_zone text NOT NULL DEFAULT 'America/New_York',
    ADD COLUMN notify boolean NOT NULL DEFAULT false,
    ADD COLUMN booked_origin text NOT NULL DEFAULT 'public_link'
        CONSTRAINT scheduling_appointments_origin CHECK (booked_origin IN {_ORIGINS}),
    ADD COLUMN booked_by uuid,
    ADD COLUMN booked_by_module text NOT NULL DEFAULT 'intake',
    ADD COLUMN rescheduled_from uuid,
    ADD COLUMN rescheduled_to uuid,
    ADD COLUMN reminder_sent_at timestamptz,
    ADD COLUMN alerted_at timestamptz,
    ADD COLUMN updated_at timestamptz,
    ADD COLUMN source text NOT NULL DEFAULT 'intake'
        CONSTRAINT scheduling_appointments_source CHECK (source IN ('person', 'intake', 'legacy')),
    ADD COLUMN legacy_id text;
UPDATE public.scheduling_appointments
    SET mode = CASE mode WHEN 'home' THEN 'delivery' ELSE 'in_person' END,
        purpose = 'setup',
        updated_at = COALESCE(decided_at, created_at);
UPDATE public.scheduling_appointments AS a
    SET order_id = c.order_id, contact_id = c.patient_id
    FROM public.intake_cases AS c
    WHERE c.id = a.record_id AND c.tenant_id = a.tenant_id;
ALTER TABLE public.scheduling_appointments
    ALTER COLUMN record_type DROP DEFAULT,
    ALTER COLUMN time_zone DROP DEFAULT,
    ALTER COLUMN notify SET DEFAULT true,
    ALTER COLUMN booked_origin DROP DEFAULT,
    ALTER COLUMN booked_by_module SET DEFAULT '',
    ALTER COLUMN source DROP DEFAULT,
    ALTER COLUMN updated_at SET NOT NULL;
ALTER TABLE public.scheduling_appointments
    ADD CONSTRAINT scheduling_appointments_mode CHECK (mode IN {_MODES}),
    ADD CONSTRAINT scheduling_appointments_status CHECK (status IN {_STATUSES}),
    ADD CONSTRAINT scheduling_appointments_window CHECK (starts_at < ends_at),
    ADD CONSTRAINT scheduling_appointments_hold CHECK (
        held_until IS NULL
        OR (resource_id IS NOT NULL AND seat IS NOT NULL AND held_until >= ends_at)
    ),
    ADD CONSTRAINT scheduling_appointments_no_double_booking EXCLUDE USING gist (
        tenant_id WITH =,
        resource_id WITH =,
        seat WITH =,
        tstzrange(starts_at, held_until, '[)') WITH &&
    ) WHERE (held_until IS NOT NULL);
DROP INDEX public.intake_appointments_case_idx;
DROP INDEX public.intake_appointments_time_idx;
CREATE INDEX scheduling_appointments_record_idx
    ON public.scheduling_appointments (tenant_id, record_type, record_id);
CREATE INDEX scheduling_appointments_time_idx
    ON public.scheduling_appointments (tenant_id, starts_at, status);
CREATE INDEX scheduling_appointments_order_idx
    ON public.scheduling_appointments (tenant_id, order_id) WHERE order_id IS NOT NULL;
CREATE INDEX scheduling_appointments_contact_idx
    ON public.scheduling_appointments (tenant_id, contact_id) WHERE contact_id IS NOT NULL;

CREATE FUNCTION public.scheduling_seat_fits() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    room integer;
BEGIN
    SELECT capacity INTO room FROM public.scheduling_resources
        WHERE id = NEW.resource_id AND tenant_id = NEW.tenant_id;
    IF room IS NULL OR NEW.seat > room THEN
        RAISE EXCEPTION 'the seat is past the resource''s capacity'
            USING ERRCODE = 'check_violation',
                  CONSTRAINT = 'scheduling_appointments_seat_fits';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER scheduling_appointments_seat_fits
    BEFORE INSERT OR UPDATE OF resource_id, seat, held_until ON public.scheduling_appointments
    FOR EACH ROW WHEN (NEW.held_until IS NOT NULL)
    EXECUTE FUNCTION public.scheduling_seat_fits();

CREATE TABLE public.scheduling_appointment_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    appointment_id uuid NOT NULL REFERENCES public.scheduling_appointments (id),
    at timestamptz NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    from_status text,
    to_status text NOT NULL
        CONSTRAINT scheduling_appointment_history_to CHECK (to_status IN {_STATUSES}),
    origin text NOT NULL
        CONSTRAINT scheduling_appointment_history_origin CHECK (origin IN {_ORIGINS}),
    by_user uuid,
    by_module text NOT NULL DEFAULT '',
    reason text NOT NULL DEFAULT ''
);
CREATE INDEX scheduling_appointment_history_idx
    ON public.scheduling_appointment_history (tenant_id, appointment_id, at, seq);
INSERT INTO public.scheduling_appointment_history
    (id, tenant_id, appointment_id, at, from_status, to_status, origin, by_user, by_module)
    SELECT gen_random_uuid(), tenant_id, id, updated_at, NULL, status,
           CASE WHEN decided_by IS NULL THEN 'public_link' ELSE 'person' END, decided_by,
           'intake'
    FROM public.scheduling_appointments;

CREATE TABLE public.scheduling_settings (
    tenant_id uuid PRIMARY KEY,
    reminder_hours integer NOT NULL DEFAULT 24
        CONSTRAINT scheduling_settings_reminder CHECK (reminder_hours BETWEEN 0 AND 168),
    confirm_alert_hours integer NOT NULL DEFAULT 48
        CONSTRAINT scheduling_settings_alert CHECK (confirm_alert_hours BETWEEN 0 AND 336),
    send_confirmations boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

ALTER TABLE public.workqueue_items DROP CONSTRAINT workqueue_items_source;
ALTER TABLE public.workqueue_items ADD CONSTRAINT workqueue_items_source
    CHECK (source IN ('person', 'intake', 'orders', 'scheduling', 'legacy'));
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
