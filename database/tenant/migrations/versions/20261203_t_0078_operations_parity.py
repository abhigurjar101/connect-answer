"""Operations parity, final round: inventory, shipping, compliance, resupply, routes.

Each section below names what it adds. Every change is additive. Forward-only.

Revision ID: t_0078
Revises: t_0077
Create Date: 2026-12-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0078"
down_revision: str | None = "t_0077"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# --- section: inventory (photos, service areas, unit conversion, direct purchases) ---
_INVENTORY = """
-- Unit conversion: an item is bought in a purchase unit (a case) of so many stock units.
ALTER TABLE public.inventory_items
    ADD COLUMN purchase_unit text NOT NULL DEFAULT '',
    ADD COLUMN units_per_purchase integer NOT NULL DEFAULT 1
        CONSTRAINT inventory_items_units_per CHECK (units_per_purchase BETWEEN 1 AND 100000),
    ADD COLUMN photo_document_id uuid;

-- Warehouse service areas: the ZIP codes (and city) a location serves, with a daily limit.
CREATE TABLE public.inventory_service_areas (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    location_id uuid NOT NULL REFERENCES public.inventory_locations (id),
    postal_code text NOT NULL
        CONSTRAINT inventory_service_areas_zip CHECK (postal_code ~ '^[0-9]{5}$'),
    city text NOT NULL DEFAULT '',
    daily_limit integer
        CONSTRAINT inventory_service_areas_limit
        CHECK (daily_limit IS NULL OR daily_limit BETWEEN 1 AND 10000),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    CONSTRAINT inventory_service_areas_once UNIQUE (tenant_id, location_id, postal_code, city)
);
CREATE INDEX inventory_service_areas_zip_idx
    ON public.inventory_service_areas (tenant_id, postal_code);

-- Unit conversion on a vendor's catalog line (NULL: the item's own) and an order line.
ALTER TABLE public.payables_vendor_items
    ADD COLUMN purchase_unit text NOT NULL DEFAULT '',
    ADD COLUMN units_per_purchase integer
        CONSTRAINT payables_vendor_items_units_per
        CHECK (units_per_purchase IS NULL OR units_per_purchase BETWEEN 1 AND 100000);
ALTER TABLE public.payables_po_lines
    ADD COLUMN purchase_unit text NOT NULL DEFAULT '',
    ADD COLUMN units_per integer NOT NULL DEFAULT 1
        CONSTRAINT payables_po_lines_units_per CHECK (units_per BETWEEN 1 AND 100000);

-- Direct purchases: bought without a purchase order, received into stock by a person.
CREATE TABLE public.payables_purchases (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    number text NOT NULL,
    vendor_id uuid NOT NULL REFERENCES public.payables_vendors (id),
    status text NOT NULL CONSTRAINT payables_purchases_status
        CHECK (status IN ('draft', 'received', 'cancelled')),
    purchased_on date NOT NULL,
    currency text NOT NULL
        CONSTRAINT payables_purchases_currency CHECK (currency ~ '^[A-Z]{3}$'),
    total bigint NOT NULL CONSTRAINT payables_purchases_total CHECK (total >= 0),
    location_id uuid,
    vendor_reference text NOT NULL DEFAULT '',
    notes text NOT NULL DEFAULT '',
    tracking jsonb NOT NULL DEFAULT '[]'::jsonb,
    status_reason text NOT NULL DEFAULT '',
    received_at timestamptz,
    received_by uuid,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    source text NOT NULL DEFAULT 'person'
        CONSTRAINT payables_purchases_source CHECK (source IN ('person', 'legacy')),
    legacy_id text,
    CONSTRAINT payables_purchases_number_once UNIQUE (tenant_id, number),
    CONSTRAINT payables_purchases_received
        CHECK ((status = 'received') = (received_at IS NOT NULL)),
    CONSTRAINT payables_purchases_cancelled
        CHECK (status <> 'cancelled' OR status_reason <> '')
);
CREATE INDEX payables_purchases_status_idx
    ON public.payables_purchases (tenant_id, status, purchased_on DESC);

CREATE TABLE public.payables_purchase_lines (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    purchase_id uuid NOT NULL REFERENCES public.payables_purchases (id),
    line_no integer NOT NULL CONSTRAINT payables_purchase_lines_no CHECK (line_no >= 1),
    item_id uuid,
    description text NOT NULL DEFAULT '',
    quantity integer NOT NULL CONSTRAINT payables_purchase_lines_quantity CHECK (quantity >= 1),
    unit_cost bigint NOT NULL CONSTRAINT payables_purchase_lines_cost CHECK (unit_cost >= 0),
    purchase_unit text NOT NULL DEFAULT '',
    units_per integer NOT NULL DEFAULT 1
        CONSTRAINT payables_purchase_lines_units_per CHECK (units_per BETWEEN 1 AND 100000),
    lot text NOT NULL DEFAULT '',
    expires_on date,
    serials text[] NOT NULL DEFAULT '{}',
    movement_ids uuid[] NOT NULL DEFAULT '{}',
    CONSTRAINT payables_purchase_lines_one_no UNIQUE (purchase_id, line_no)
);
CREATE INDEX payables_purchase_lines_item_idx
    ON public.payables_purchase_lines (tenant_id, item_id) WHERE item_id IS NOT NULL;

ALTER TABLE public.payables_history DROP CONSTRAINT payables_history_kind;
ALTER TABLE public.payables_history ADD CONSTRAINT payables_history_kind
    CHECK (record_kind IN ('purchase_order', 'bill', 'purchase'));
"""
# --- end section: inventory ---

# --- section: shipping (orders shipments, return labels, defaults per order type) ---
# - `orders_shipments` gains `direction` (outbound to the contact, inbound for a return
#   label), `signature` (none, required, adult) and `ship_from_branch_id` (the client's
#   location it left from or goes back to, when named). Every shipment so far is outbound
#   with no signature.
# - `orders_shipping_defaults` is new: per order type ('' for every type) the box, its size
#   and weight, carrier, service, signature and ship-from branch a new label starts with.
_SHIPPING = """
ALTER TABLE public.orders_shipments
    ADD COLUMN direction text NOT NULL DEFAULT 'outbound'
        CONSTRAINT orders_shipments_direction CHECK (direction IN ('outbound', 'inbound')),
    ADD COLUMN signature text NOT NULL DEFAULT 'none'
        CONSTRAINT orders_shipments_signature CHECK (signature IN ('none', 'required', 'adult')),
    ADD COLUMN ship_from_branch_id uuid;

CREATE TABLE public.orders_shipping_defaults (
    tenant_id uuid NOT NULL,
    order_type text NOT NULL
        CONSTRAINT orders_shipping_defaults_type CHECK (length(order_type) <= 40),
    box_name text NOT NULL DEFAULT ''
        CONSTRAINT orders_shipping_defaults_box CHECK (length(box_name) <= 60),
    length_mm integer NOT NULL DEFAULT 0
        CONSTRAINT orders_shipping_defaults_length CHECK (length_mm BETWEEN 0 AND 3000),
    width_mm integer NOT NULL DEFAULT 0
        CONSTRAINT orders_shipping_defaults_width CHECK (width_mm BETWEEN 0 AND 3000),
    height_mm integer NOT NULL DEFAULT 0
        CONSTRAINT orders_shipping_defaults_height CHECK (height_mm BETWEEN 0 AND 3000),
    weight_grams integer
        CONSTRAINT orders_shipping_defaults_weight
        CHECK (weight_grams IS NULL OR weight_grams BETWEEN 1 AND 70000),
    carrier text NOT NULL DEFAULT '',
    service text NOT NULL DEFAULT '',
    signature text NOT NULL DEFAULT 'none'
        CONSTRAINT orders_shipping_defaults_signature
        CHECK (signature IN ('none', 'required', 'adult')),
    ship_from_branch_id uuid,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, order_type)
);
"""
# --- end section: shipping ---

# --- section: compliance ---
# - `compliance_devices`: the maker's system, a second trial linked to the first, taken out
#   of its bucket, added at the maker, the order made when met, long-term tracking; a new
#   status `error` (a person's, with a reason).
# - `compliance_usage.source` gains `report` (days a person accepted from a report).
# - `compliance_settings`: follow-up days per bucket, orders when met, long-term tracking,
#   makers' reports downloaded on a schedule.
# - `compliance_notes`, `compliance_follow_ups`, `compliance_reports` (documents read for a
#   person to accept), `compliance_therapy` (one row per device and day),
#   `compliance_long_term_checks` (never changed).
# - `orders_orders.source` and `orders_items.source` gain `compliance`.
_COMPLIANCE = """
ALTER TABLE public.compliance_devices DROP CONSTRAINT compliance_devices_status;
ALTER TABLE public.compliance_devices ADD CONSTRAINT compliance_devices_status
    CHECK (status IN ('monitoring', 'at_risk', 'met', 'not_met', 'error', 'ended'));
ALTER TABLE public.compliance_device_history DROP CONSTRAINT compliance_device_history_to;
ALTER TABLE public.compliance_device_history ADD CONSTRAINT compliance_device_history_to
    CHECK (to_status IN ('monitoring', 'at_risk', 'met', 'not_met', 'error', 'ended'));
ALTER TABLE public.compliance_devices
    ADD COLUMN maker text NOT NULL DEFAULT '',
    ADD COLUMN trial integer NOT NULL DEFAULT 1
        CONSTRAINT compliance_devices_trial CHECK (trial IN (1, 2)),
    ADD COLUMN first_trial_id uuid REFERENCES public.compliance_devices (id),
    ADD COLUMN removed_reason text NOT NULL DEFAULT '',
    ADD COLUMN removed_at timestamptz,
    ADD COLUMN enrolled_at timestamptz,
    ADD COLUMN met_order_id uuid,
    ADD COLUMN long_term_since date,
    ADD COLUMN next_check_on date,
    ADD CONSTRAINT compliance_devices_error CHECK (status <> 'error' OR status_reason <> ''),
    ADD CONSTRAINT compliance_devices_second CHECK ((trial = 2) = (first_trial_id IS NOT NULL)),
    ADD CONSTRAINT compliance_devices_removed
        CHECK ((removed_reason = '') = (removed_at IS NULL));
CREATE INDEX compliance_devices_check_idx
    ON public.compliance_devices (tenant_id, next_check_on) WHERE next_check_on IS NOT NULL;

ALTER TABLE public.compliance_usage DROP CONSTRAINT compliance_usage_source;
ALTER TABLE public.compliance_usage ADD CONSTRAINT compliance_usage_source
    CHECK (source IN ('vendor', 'manual', 'report', 'legacy'));

ALTER TABLE public.compliance_settings
    ADD COLUMN follow_up_days jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN order_when_met boolean NOT NULL DEFAULT false,
    ADD COLUMN met_order_type text NOT NULL DEFAULT '',
    ADD COLUMN met_order_codes text[] NOT NULL DEFAULT '{}',
    ADD COLUMN long_term boolean NOT NULL DEFAULT false,
    ADD COLUMN long_term_every_days integer NOT NULL DEFAULT 90
        CONSTRAINT compliance_settings_every CHECK (long_term_every_days BETWEEN 7 AND 366),
    ADD COLUMN long_term_orders boolean NOT NULL DEFAULT false,
    ADD COLUMN report_every_days integer NOT NULL DEFAULT 0
        CONSTRAINT compliance_settings_reports CHECK (report_every_days BETWEEN 0 AND 366);

CREATE TABLE public.compliance_notes (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    device_id uuid NOT NULL REFERENCES public.compliance_devices (id),
    body text NOT NULL CONSTRAINT compliance_notes_body CHECK (length(body) BETWEEN 1 AND 2000),
    created_at timestamptz NOT NULL,
    created_by uuid,
    closed_at timestamptz,
    closed_by uuid
);
CREATE INDEX compliance_notes_device_idx
    ON public.compliance_notes (tenant_id, device_id, created_at);

CREATE TABLE public.compliance_follow_ups (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    device_id uuid NOT NULL REFERENCES public.compliance_devices (id),
    due_on date NOT NULL,
    origin text NOT NULL
        CONSTRAINT compliance_follow_ups_origin CHECK (origin IN ('schedule', 'person')),
    bucket text NOT NULL DEFAULT '',
    note text NOT NULL DEFAULT '',
    assignee_id uuid,
    created_at timestamptz NOT NULL,
    created_by uuid,
    done_at timestamptz,
    done_by uuid,
    done_note text NOT NULL DEFAULT '',
    raised_at timestamptz
);
CREATE INDEX compliance_follow_ups_due_idx
    ON public.compliance_follow_ups (tenant_id, due_on) WHERE done_at IS NULL;
CREATE INDEX compliance_follow_ups_device_idx
    ON public.compliance_follow_ups (tenant_id, device_id);

CREATE TABLE public.compliance_reports (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    device_id uuid NOT NULL REFERENCES public.compliance_devices (id),
    document_id uuid NOT NULL,
    origin text NOT NULL
        CONSTRAINT compliance_reports_origin CHECK (origin IN ('maker', 'upload', 'document')),
    period_start date,
    period_end date,
    created_at timestamptz NOT NULL,
    created_by uuid,
    read_status text NOT NULL
        CONSTRAINT compliance_reports_read CHECK (read_status IN
            ('not_read', 'queued', 'proposed', 'accepted', 'rejected', 'failed')),
    attempts integer NOT NULL DEFAULT 0,
    next_try_at timestamptz,
    problem text NOT NULL DEFAULT '',
    proposed jsonb NOT NULL DEFAULT '[]'::jsonb,
    decided_at timestamptz,
    decided_by uuid,
    decision_note text NOT NULL DEFAULT ''
);
CREATE INDEX compliance_reports_device_idx
    ON public.compliance_reports (tenant_id, device_id, created_at);
CREATE INDEX compliance_reports_queue_idx
    ON public.compliance_reports (tenant_id, next_try_at) WHERE read_status = 'queued';

CREATE TABLE public.compliance_therapy (
    device_id uuid NOT NULL REFERENCES public.compliance_devices (id),
    day date NOT NULL,
    tenant_id uuid NOT NULL,
    minutes integer NOT NULL CONSTRAINT compliance_therapy_minutes CHECK (minutes BETWEEN 0 AND 1440),
    ahi numeric(6, 2),
    leak_median numeric(6, 2),
    leak_95 numeric(6, 2),
    pressure_median numeric(6, 2),
    pressure_95 numeric(6, 2),
    pressure_max numeric(6, 2),
    hourly integer[] NOT NULL DEFAULT '{}',
    settings jsonb NOT NULL DEFAULT '{}'::jsonb,
    received_at timestamptz NOT NULL,
    CONSTRAINT compliance_therapy_pkey PRIMARY KEY (device_id, day)
);

CREATE TABLE public.compliance_long_term_checks (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    device_id uuid NOT NULL REFERENCES public.compliance_devices (id),
    period_start date NOT NULL,
    period_end date NOT NULL,
    checked_at timestamptz NOT NULL,
    result text NOT NULL
        CONSTRAINT compliance_long_term_checks_result CHECK (result IN ('met', 'low', 'no_data')),
    days_known integer NOT NULL,
    days_counting integer NOT NULL,
    days_required integer NOT NULL,
    min_minutes integer NOT NULL,
    rule_set_id uuid,
    rule_version integer NOT NULL DEFAULT 0,
    order_id uuid,
    CONSTRAINT compliance_long_term_checks_order CHECK (period_start <= period_end)
);
CREATE INDEX compliance_long_term_checks_device_idx
    ON public.compliance_long_term_checks (tenant_id, device_id, checked_at);
CREATE TRIGGER compliance_long_term_checks_kept
    BEFORE UPDATE OR DELETE ON public.compliance_long_term_checks
    FOR EACH ROW EXECUTE FUNCTION public.compliance_kept();

ALTER TABLE public.orders_orders DROP CONSTRAINT orders_orders_source;
ALTER TABLE public.orders_orders ADD CONSTRAINT orders_orders_source
    CHECK (source IN ('person', 'intake', 'resupply', 'compliance', 'legacy'));
ALTER TABLE public.orders_items DROP CONSTRAINT orders_items_source;
ALTER TABLE public.orders_items ADD CONSTRAINT orders_items_source
    CHECK (source IN ('person', 'intake', 'resupply', 'compliance', 'legacy'));
"""
# --- end section: compliance ---

# --- section: resupply ---
# - `resupply_program_items` gains `role` (mask, tubing or none): the items an enrolment's
#   primary mask or tubing chooses between.
# - `resupply_enrolment_primary` is new: the contact's current mask and tubing (the item's
#   code, the product and its size), one per role; `resupply_enrolment_primary_history`
#   keeps every change, never changed itself.
# - `resupply_cycle_items` gains `product`: the primary's product and size, copied when the
#   cycle opens.
# - `resupply_question_sets` gains `order_types`: the order types a set is for (none: all).
# - `messaging_contact_times` is new: when a contact prefers to be texted or called (their
#   own time zone, some weekdays or every day). A care or marketing message waits for it.
_RESUPPLY = """
ALTER TABLE public.resupply_program_items
    ADD COLUMN role text NOT NULL DEFAULT ''
        CONSTRAINT resupply_program_items_role CHECK (role IN ('', 'mask', 'tubing'));

CREATE TABLE public.resupply_enrolment_primary (
    enrolment_id uuid NOT NULL REFERENCES public.resupply_enrolments (id),
    role text NOT NULL CONSTRAINT resupply_enrolment_primary_role
        CHECK (role IN ('mask', 'tubing')),
    tenant_id uuid NOT NULL,
    code text NOT NULL CONSTRAINT resupply_enrolment_primary_code
        CHECK (length(code) BETWEEN 1 AND 20),
    product text NOT NULL DEFAULT '' CONSTRAINT resupply_enrolment_primary_product
        CHECK (length(product) <= 120),
    size text NOT NULL DEFAULT '' CONSTRAINT resupply_enrolment_primary_size
        CHECK (length(size) <= 40),
    set_at timestamptz NOT NULL,
    set_by uuid,
    PRIMARY KEY (enrolment_id, role)
);

CREATE TABLE public.resupply_enrolment_primary_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    enrolment_id uuid NOT NULL REFERENCES public.resupply_enrolments (id),
    role text NOT NULL CONSTRAINT resupply_enrolment_primary_history_role
        CHECK (role IN ('mask', 'tubing')),
    from_code text NOT NULL DEFAULT '',
    from_product text NOT NULL DEFAULT '',
    from_size text NOT NULL DEFAULT '',
    to_code text NOT NULL DEFAULT '',
    to_product text NOT NULL DEFAULT '',
    to_size text NOT NULL DEFAULT '',
    at timestamptz NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    by_user uuid,
    reason text NOT NULL DEFAULT '' CONSTRAINT resupply_enrolment_primary_history_reason
        CHECK (length(reason) <= 500)
);
CREATE INDEX resupply_enrolment_primary_history_idx
    ON public.resupply_enrolment_primary_history (tenant_id, enrolment_id, at, seq);
CREATE TRIGGER resupply_enrolment_primary_history_kept
    BEFORE UPDATE OR DELETE ON public.resupply_enrolment_primary_history
    FOR EACH ROW EXECUTE FUNCTION public.resupply_history_kept();

ALTER TABLE public.resupply_cycle_items
    ADD COLUMN product text NOT NULL DEFAULT '';

ALTER TABLE public.resupply_question_sets
    ADD COLUMN order_types text[] NOT NULL DEFAULT '{}';

CREATE TABLE public.messaging_contact_times (
    contact_id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    starts text NOT NULL
        CONSTRAINT messaging_contact_times_starts CHECK (starts ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'),
    ends text NOT NULL
        CONSTRAINT messaging_contact_times_ends CHECK (ends ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'),
    days smallint[] NOT NULL DEFAULT '{}'
        CONSTRAINT messaging_contact_times_days CHECK (days <@ ARRAY[1, 2, 3, 4, 5, 6, 7]::smallint[]),
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT messaging_contact_times_window CHECK (starts <> ends)
);
"""
# --- end section: resupply ---

# --- section: routes (scheduling routes, transfers on routes, push devices) ---
# - `scheduling_route_stops` takes an inventory transfer's leg: `transfer_id` and `leg`
#   (pickup at the source, drop at the destination), with no appointment. A stop is either
#   an appointment or a transfer leg; a transfer has at most one pickup and one drop still
#   live on routes.
# - `scheduling_push_devices` is new: a person's phone that takes push notices about their
#   route (its Expo push token), one row per token in the organization.
_ROUTES = """
ALTER TABLE public.scheduling_route_stops
    ALTER COLUMN appointment_id DROP NOT NULL,
    ADD COLUMN transfer_id uuid,
    ADD COLUMN leg text CONSTRAINT scheduling_route_stops_leg
        CHECK (leg IS NULL OR leg IN ('pickup', 'drop'));
ALTER TABLE public.scheduling_route_stops ADD CONSTRAINT scheduling_route_stops_kind
    CHECK (
        (appointment_id IS NOT NULL AND transfer_id IS NULL AND leg IS NULL)
        OR (appointment_id IS NULL AND transfer_id IS NOT NULL AND leg IS NOT NULL)
    );
CREATE UNIQUE INDEX scheduling_route_stops_transfer_once
    ON public.scheduling_route_stops (tenant_id, transfer_id, leg)
    WHERE transfer_id IS NOT NULL AND status IN ('waiting', 'arrived');
CREATE INDEX scheduling_route_stops_transfer_idx
    ON public.scheduling_route_stops (tenant_id, transfer_id) WHERE transfer_id IS NOT NULL;

CREATE TABLE public.scheduling_push_devices (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    token text NOT NULL CONSTRAINT scheduling_push_devices_token
        CHECK (length(token) BETWEEN 10 AND 250),
    platform text NOT NULL CONSTRAINT scheduling_push_devices_platform
        CHECK (platform IN ('ios', 'android')),
    created_at timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL,
    CONSTRAINT scheduling_push_devices_once UNIQUE (tenant_id, token)
);
CREATE INDEX scheduling_push_devices_user_idx
    ON public.scheduling_push_devices (tenant_id, user_id, last_seen_at DESC);
"""
# --- end section: routes ---


def upgrade() -> None:
    for sql in (_INVENTORY, _SHIPPING, _COMPLIANCE, _RESUPPLY, _ROUTES):
        op.execute(sql)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
