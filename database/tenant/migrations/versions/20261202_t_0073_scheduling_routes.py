"""Scheduling parity: repeating working hours, yearly holidays, routes and technicians,
booking events that move an order, and two order follow-ups.

In the client's own database:

- `scheduling_hour_rules`: a repeating series of working hours for a resource or a
  branch (every 1 to 4 weeks, from a day, until a day or open-ended), split into a new
  series that names the old one. Ended or switched off, never deleted.
- `scheduling_hour_exceptions`: one day with other hours or none. Removed, never deleted.
- `scheduling_blocks` takes `yearly` and `series_id`: a holiday that comes back every year
  is one block per year, all naming the first; one date per series is held by the
  database.
- `scheduling_resources` takes `feed_ref`: the driver's id in an outside route feed.
- `scheduling_settings` takes `order_moves`: the order status an order moves to on each
  booking event, as the client chose (never cancelled).
- `scheduling_routes`: a resource's day of deliveries; one open route per resource and day.
- `scheduling_route_stops`: an appointment on a route, in order, and how it ended; an
  appointment is on one live stop at most.
- `scheduling_positions`: a technician's last position while on a started route, sealed,
  one row per resource. Deleted when the route is finished and twelve hours after it was
  reported at the latest; no trail is kept.
- `orders_completions` takes `delivery_address_sealed`: where the order went, frozen with
  its insurance and prices at completion.

Forward-only.

Revision ID: t_0073
Revises: t_0072
Create Date: 2026-12-02
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0073"
down_revision: str | None = "t_0072"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.scheduling_hour_rules (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    owner_kind text NOT NULL CONSTRAINT scheduling_hour_rules_owner
        CHECK (owner_kind IN ('resource', 'branch')),
    owner_id uuid NOT NULL,
    starts_on date NOT NULL,
    ends_on date,
    every_weeks smallint NOT NULL DEFAULT 1 CONSTRAINT scheduling_hour_rules_every
        CHECK (every_weeks BETWEEN 1 AND 4),
    intervals jsonb NOT NULL,
    note text NOT NULL DEFAULT '',
    split_from uuid REFERENCES public.scheduling_hour_rules (id),
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    created_by uuid,
    CONSTRAINT scheduling_hour_rules_range CHECK (ends_on IS NULL OR ends_on >= starts_on)
);
CREATE INDEX scheduling_hour_rules_owner_idx
    ON public.scheduling_hour_rules (tenant_id, owner_kind, owner_id, starts_on);

CREATE TABLE public.scheduling_hour_exceptions (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    owner_kind text NOT NULL CONSTRAINT scheduling_hour_exceptions_owner
        CHECK (owner_kind IN ('resource', 'branch')),
    owner_id uuid NOT NULL,
    day date NOT NULL,
    stretches jsonb NOT NULL,
    reason text NOT NULL DEFAULT '',
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    created_by uuid
);
CREATE UNIQUE INDEX scheduling_hour_exceptions_one_a_day
    ON public.scheduling_hour_exceptions (tenant_id, owner_kind, owner_id, day) WHERE active;
CREATE INDEX scheduling_hour_exceptions_owner_idx
    ON public.scheduling_hour_exceptions (tenant_id, owner_kind, owner_id, day);

ALTER TABLE public.scheduling_blocks
    ADD COLUMN yearly boolean NOT NULL DEFAULT false,
    ADD COLUMN series_id uuid;
ALTER TABLE public.scheduling_blocks ADD CONSTRAINT scheduling_blocks_yearly
    CHECK (NOT yearly OR (kind = 'holiday' AND series_id IS NOT NULL));
CREATE UNIQUE INDEX scheduling_blocks_series_once
    ON public.scheduling_blocks (tenant_id, series_id, starts_at) WHERE series_id IS NOT NULL;

ALTER TABLE public.scheduling_resources ADD COLUMN feed_ref text NOT NULL DEFAULT '';
CREATE UNIQUE INDEX scheduling_resources_feed_ref
    ON public.scheduling_resources (tenant_id, feed_ref) WHERE feed_ref <> '';

ALTER TABLE public.scheduling_settings
    ADD COLUMN order_moves jsonb NOT NULL DEFAULT '{}'::jsonb;

CREATE INDEX scheduling_appointments_mode_day_idx
    ON public.scheduling_appointments (tenant_id, mode, starts_at);

CREATE TABLE public.scheduling_routes (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    day date NOT NULL,
    resource_id uuid NOT NULL REFERENCES public.scheduling_resources (id),
    branch_id uuid,
    status text NOT NULL CONSTRAINT scheduling_routes_status
        CHECK (status IN ('planned', 'started', 'finished', 'cancelled')),
    source text NOT NULL DEFAULT 'person' CONSTRAINT scheduling_routes_source
        CHECK (source IN ('person', 'feed')),
    feed_ref text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    created_by uuid,
    updated_at timestamptz NOT NULL,
    started_at timestamptz,
    finished_at timestamptz,
    optimized_at timestamptz
);
CREATE UNIQUE INDEX scheduling_routes_one_a_day
    ON public.scheduling_routes (tenant_id, resource_id, day) WHERE status <> 'cancelled';
CREATE INDEX scheduling_routes_day_idx ON public.scheduling_routes (tenant_id, day);

CREATE TABLE public.scheduling_route_stops (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    route_id uuid NOT NULL REFERENCES public.scheduling_routes (id),
    appointment_id uuid NOT NULL REFERENCES public.scheduling_appointments (id),
    position integer NOT NULL CONSTRAINT scheduling_route_stops_position CHECK (position > 0),
    status text NOT NULL CONSTRAINT scheduling_route_stops_status
        CHECK (status IN ('waiting', 'arrived', 'delivered', 'not_delivered', 'removed')),
    drive_minutes integer CONSTRAINT scheduling_route_stops_drive CHECK (drive_minutes >= 0),
    arrive_by timestamptz,
    arrived_at timestamptz,
    finished_at timestamptz,
    reason_code text NOT NULL DEFAULT '',
    note text NOT NULL DEFAULT '',
    proof_document_id uuid,
    photo_document_id uuid,
    by_user uuid,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT scheduling_route_stops_reason
        CHECK ((status = 'not_delivered') = (reason_code <> ''))
);
CREATE UNIQUE INDEX scheduling_route_stops_once
    ON public.scheduling_route_stops (tenant_id, appointment_id) WHERE status <> 'removed';
CREATE INDEX scheduling_route_stops_route_idx
    ON public.scheduling_route_stops (tenant_id, route_id, position);

CREATE TABLE public.scheduling_positions (
    tenant_id uuid NOT NULL,
    resource_id uuid NOT NULL REFERENCES public.scheduling_resources (id),
    user_id uuid NOT NULL,
    route_id uuid NOT NULL REFERENCES public.scheduling_routes (id),
    place_sealed bytea NOT NULL,
    reported_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, resource_id)
);

ALTER TABLE public.orders_completions ADD COLUMN delivery_address_sealed bytea;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
