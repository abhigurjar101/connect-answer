"""Inventory (wave 3, step 2): items, locations, stock, serial units, lots, movements,
allocations to order items, counts and settings; and an order's delivery.

New tables, nothing renamed:

- `inventory_items`: the catalog (code, name, billing code, manufacturer, unit, serialized,
  lot-tracked, reorder point, active), with when it was flagged low. A code once per client.
- `inventory_locations`: a warehouse, a vehicle or a branch shelf, per branch.
- `inventory_lots`: an item's lots with their expiry date.
- `inventory_stock`: on hand and allocated per item, location and lot. The database refuses
  on hand below zero and allocated below zero or above on hand.
- `inventory_serials`: one row per serial unit with its status; at exactly one location
  while in stock or allocated, at none once delivered or written off.
- `inventory_movements`: every change of stock (receive, transfer, allocate, release,
  consume, return, adjust, write-off), with who and why. Only added: a trigger refuses
  changing or removing one. An adjustment or a write-off has a reason.
- `inventory_allocations`: stock held for an order item (by id, no key into orders), held,
  consumed or released. A serial unit is held once.
- `inventory_counts`: a cycle count of one location with its lines and reason.
- `inventory_settings`: when an expiring lot is flagged.
- `orders_deliveries` (owned by `orders`): how an order is delivered and when it was, one
  row per order.

`workqueue_items` may now be raised by inventory (`source` "inventory").

Revision ID: t_0032
Revises: t_0031
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0032"
down_revision: str | None = "t_0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SOURCE = "CHECK (source IN ('person', 'legacy'))"
_KINDS = (
    "('receive', 'transfer', 'allocate', 'release', 'consume', 'return', 'adjust', 'write_off')"
)

_SQL = f"""
CREATE TABLE public.inventory_items (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    billing_code text NOT NULL DEFAULT '',
    manufacturer text NOT NULL DEFAULT '',
    unit text NOT NULL DEFAULT 'each',
    serialized boolean NOT NULL DEFAULT false,
    lot_tracked boolean NOT NULL DEFAULT false,
    reorder_point integer NOT NULL DEFAULT 0
        CONSTRAINT inventory_items_reorder CHECK (reorder_point >= 0),
    active boolean NOT NULL DEFAULT true,
    low_alerted_at timestamptz,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    source text NOT NULL CONSTRAINT inventory_items_source {_SOURCE},
    legacy_id text,
    CONSTRAINT inventory_items_code_unique UNIQUE (tenant_id, code),
    CONSTRAINT inventory_items_tracking CHECK (NOT (serialized AND lot_tracked))
);

CREATE TABLE public.inventory_locations (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    kind text NOT NULL
        CONSTRAINT inventory_locations_kind CHECK (kind IN ('warehouse', 'vehicle', 'shelf')),
    branch_id uuid,
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    source text NOT NULL CONSTRAINT inventory_locations_source {_SOURCE},
    legacy_id text,
    CONSTRAINT inventory_locations_code_unique UNIQUE (tenant_id, code)
);

CREATE TABLE public.inventory_lots (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    item_id uuid NOT NULL REFERENCES public.inventory_items (id),
    number text NOT NULL,
    expires_on date,
    expiry_alerted_at timestamptz,
    created_at timestamptz NOT NULL,
    CONSTRAINT inventory_lots_number_unique UNIQUE (tenant_id, item_id, number)
);

CREATE TABLE public.inventory_stock (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    item_id uuid NOT NULL REFERENCES public.inventory_items (id),
    location_id uuid NOT NULL REFERENCES public.inventory_locations (id),
    lot_id uuid REFERENCES public.inventory_lots (id),
    on_hand integer NOT NULL DEFAULT 0 CONSTRAINT inventory_stock_on_hand CHECK (on_hand >= 0),
    allocated integer NOT NULL DEFAULT 0
        CONSTRAINT inventory_stock_allocated CHECK (allocated >= 0 AND allocated <= on_hand),
    updated_at timestamptz NOT NULL,
    CONSTRAINT inventory_stock_place_unique
        UNIQUE NULLS NOT DISTINCT (tenant_id, item_id, location_id, lot_id)
);
CREATE INDEX inventory_stock_location_idx ON public.inventory_stock (tenant_id, location_id);

CREATE TABLE public.inventory_serials (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    item_id uuid NOT NULL REFERENCES public.inventory_items (id),
    serial text NOT NULL,
    status text NOT NULL CONSTRAINT inventory_serials_status
        CHECK (status IN ('in_stock', 'allocated', 'delivered', 'written_off')),
    location_id uuid REFERENCES public.inventory_locations (id),
    lot_id uuid REFERENCES public.inventory_lots (id),
    order_id uuid,
    order_item_id uuid,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    source text NOT NULL DEFAULT 'person' CONSTRAINT inventory_serials_source {_SOURCE},
    legacy_id text,
    CONSTRAINT inventory_serials_unique UNIQUE (tenant_id, item_id, serial),
    CONSTRAINT inventory_serials_one_place
        CHECK ((status IN ('in_stock', 'allocated')) = (location_id IS NOT NULL)),
    CONSTRAINT inventory_serials_order CHECK (status <> 'allocated' OR order_id IS NOT NULL)
);
CREATE INDEX inventory_serials_place_idx
    ON public.inventory_serials (tenant_id, item_id, status, location_id);

CREATE TABLE public.inventory_movements (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    at timestamptz NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    kind text NOT NULL CONSTRAINT inventory_movements_kind CHECK (kind IN {_KINDS}),
    item_id uuid NOT NULL REFERENCES public.inventory_items (id),
    quantity integer NOT NULL CONSTRAINT inventory_movements_quantity CHECK (quantity > 0),
    from_location_id uuid REFERENCES public.inventory_locations (id),
    to_location_id uuid REFERENCES public.inventory_locations (id),
    lot_id uuid REFERENCES public.inventory_lots (id),
    serial_id uuid REFERENCES public.inventory_serials (id),
    order_id uuid,
    order_item_id uuid,
    count_id uuid,
    reason text NOT NULL DEFAULT '',
    by_user uuid,
    by_module text NOT NULL DEFAULT '',
    source text NOT NULL DEFAULT 'person' CONSTRAINT inventory_movements_source {_SOURCE},
    legacy_id text,
    CONSTRAINT inventory_movements_reason
        CHECK (kind NOT IN ('adjust', 'write_off') OR reason <> ''),
    CONSTRAINT inventory_movements_place
        CHECK (from_location_id IS NOT NULL OR to_location_id IS NOT NULL)
);
CREATE INDEX inventory_movements_item_idx
    ON public.inventory_movements (tenant_id, item_id, at DESC, seq DESC);
CREATE INDEX inventory_movements_order_idx
    ON public.inventory_movements (tenant_id, order_id) WHERE order_id IS NOT NULL;

CREATE FUNCTION public.inventory_movements_kept() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'a stock movement cannot be changed or removed'
        USING ERRCODE = 'restrict_violation';
END;
$$;
CREATE TRIGGER inventory_movements_kept
    BEFORE UPDATE OR DELETE ON public.inventory_movements
    FOR EACH ROW EXECUTE FUNCTION public.inventory_movements_kept();

CREATE TABLE public.inventory_allocations (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    order_item_id uuid NOT NULL,
    item_id uuid NOT NULL REFERENCES public.inventory_items (id),
    location_id uuid NOT NULL REFERENCES public.inventory_locations (id),
    lot_id uuid REFERENCES public.inventory_lots (id),
    serial_id uuid REFERENCES public.inventory_serials (id),
    quantity integer NOT NULL CONSTRAINT inventory_allocations_quantity CHECK (quantity > 0),
    status text NOT NULL CONSTRAINT inventory_allocations_status
        CHECK (status IN ('held', 'consumed', 'released')),
    by_user uuid,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE INDEX inventory_allocations_order_idx
    ON public.inventory_allocations (tenant_id, order_id, status);
CREATE UNIQUE INDEX inventory_allocations_serial_once
    ON public.inventory_allocations (serial_id) WHERE status = 'held' AND serial_id IS NOT NULL;

CREATE TABLE public.inventory_counts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    location_id uuid NOT NULL REFERENCES public.inventory_locations (id),
    reason text NOT NULL CONSTRAINT inventory_counts_reason CHECK (reason <> ''),
    lines jsonb NOT NULL,
    counted_at timestamptz NOT NULL,
    counted_by uuid
);

CREATE TABLE public.inventory_settings (
    tenant_id uuid PRIMARY KEY,
    expiry_warning_days integer NOT NULL DEFAULT 30
        CONSTRAINT inventory_settings_expiry CHECK (expiry_warning_days BETWEEN 0 AND 365),
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

CREATE TABLE public.orders_deliveries (
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    method text NOT NULL CONSTRAINT orders_deliveries_method
        CHECK (method IN ('courier', 'shipment', 'pickup', 'other')),
    status text NOT NULL CONSTRAINT orders_deliveries_status
        CHECK (status IN ('planned', 'delivered')),
    appointment_id uuid,
    shipment_id uuid,
    proof_document_id uuid,
    note text NOT NULL DEFAULT '',
    planned_at timestamptz NOT NULL,
    planned_by uuid,
    delivered_at timestamptz,
    delivered_by uuid,
    by_module text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL,
    CONSTRAINT orders_deliveries_pkey PRIMARY KEY (tenant_id, order_id),
    CONSTRAINT orders_deliveries_done CHECK ((status = 'delivered') = (delivered_at IS NOT NULL))
);

ALTER TABLE public.workqueue_items DROP CONSTRAINT workqueue_items_source;
ALTER TABLE public.workqueue_items ADD CONSTRAINT workqueue_items_source
    CHECK (source IN ('person', 'intake', 'orders', 'scheduling', 'inventory', 'legacy'));
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
