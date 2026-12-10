"""Inventory purchasing parity: item cost and change history, a location's address and
contact, two-step transfers, par levels; and in payables, a vendor's catalog, the vendor's
part number on an order line and how an order was sent.

New tables, nothing renamed:

- `inventory_transfers` and `inventory_transfer_lines`: stock moving from one location to
  another in two steps (requested, shipped, received; or cancelled while requested), with
  the serial numbers moved and how many of each line arrived.
- `inventory_par_levels`: the least and the most of an item wanted at one location, once
  per item and location, with when it was flagged below its least.
- `inventory_changes`: every change of an item, a location or a par level, field by field.
  Only added: a trigger refuses changing or removing one.
- `inventory_counters`: the transfer numbers.
- `payables_vendor_items`: a vendor's catalog: an inventory item (by id), the vendor's
  part number, cost and currency, the least it sells, whether it is the preferred vendor
  of the item (once per item), active.

New columns, all with a default:

- `inventory_items`: `unit_cost` (minor units, may be unknown) and `cost_currency`.
- `inventory_locations`: address lines, city, region, postal code, contact name, phone,
  email and fax.
- `inventory_serials`: `transfer_id`; a unit may now be `in_transit` (at no location) on a
  transfer, and an allocated unit is held for an order or a transfer.
- `inventory_movements`: `transfer_id`; new kinds `transfer_out` (it left the source) and
  `transfer_in` (it arrived).
- `payables_po_lines`: `vendor_part_number`.
- `payables_purchase_orders`: `sent_via` (email, edi, portal, other), `sent_to`,
  `sent_reference`, `tracking` (the carriers' tracking numbers) and `copied_from`.

`workqueue_items` already takes `source` "inventory" (below-par items). Forward-only.

Revision ID: t_0070
Revises: t_0069
Create Date: 2026-12-02
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0070"
down_revision: str | None = "t_0069"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS = (
    "('receive', 'transfer', 'allocate', 'release', 'consume', 'return', 'adjust', 'write_off',"
    " 'transfer_out', 'transfer_in')"
)

_SQL = f"""
ALTER TABLE public.inventory_items
    ADD COLUMN unit_cost bigint
        CONSTRAINT inventory_items_cost CHECK (unit_cost IS NULL OR unit_cost >= 0),
    ADD COLUMN cost_currency text NOT NULL DEFAULT '',
    ADD CONSTRAINT inventory_items_cost_currency
        CHECK (unit_cost IS NULL OR cost_currency ~ '^[A-Z]{{3}}$');

ALTER TABLE public.inventory_locations
    ADD COLUMN line1 text NOT NULL DEFAULT '',
    ADD COLUMN line2 text NOT NULL DEFAULT '',
    ADD COLUMN city text NOT NULL DEFAULT '',
    ADD COLUMN region text NOT NULL DEFAULT '',
    ADD COLUMN postal_code text NOT NULL DEFAULT '',
    ADD COLUMN contact_name text NOT NULL DEFAULT '',
    ADD COLUMN phone text NOT NULL DEFAULT '',
    ADD COLUMN email text NOT NULL DEFAULT '',
    ADD COLUMN fax text NOT NULL DEFAULT '';

CREATE TABLE public.inventory_counters (
    tenant_id uuid NOT NULL,
    series text NOT NULL,
    next_value bigint NOT NULL CONSTRAINT inventory_counters_next CHECK (next_value >= 1),
    CONSTRAINT inventory_counters_pkey PRIMARY KEY (tenant_id, series)
);

CREATE TABLE public.inventory_transfers (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    number text NOT NULL,
    from_location_id uuid NOT NULL REFERENCES public.inventory_locations (id),
    to_location_id uuid NOT NULL REFERENCES public.inventory_locations (id),
    status text NOT NULL CONSTRAINT inventory_transfers_status
        CHECK (status IN ('requested', 'shipped', 'received', 'cancelled')),
    note text NOT NULL DEFAULT '',
    tracking text NOT NULL DEFAULT '',
    reason text NOT NULL DEFAULT '',
    requested_by uuid,
    shipped_at timestamptz,
    shipped_by uuid,
    received_at timestamptz,
    received_by uuid,
    cancelled_at timestamptz,
    cancelled_by uuid,
    by_module text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT inventory_transfers_number_unique UNIQUE (tenant_id, number),
    CONSTRAINT inventory_transfers_places CHECK (from_location_id <> to_location_id),
    CONSTRAINT inventory_transfers_shipped
        CHECK ((status IN ('shipped', 'received')) = (shipped_at IS NOT NULL)),
    CONSTRAINT inventory_transfers_cancelled
        CHECK (status <> 'cancelled' OR (cancelled_at IS NOT NULL AND reason <> ''))
);
CREATE INDEX inventory_transfers_status_idx
    ON public.inventory_transfers (tenant_id, status, created_at DESC);

CREATE TABLE public.inventory_transfer_lines (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    transfer_id uuid NOT NULL REFERENCES public.inventory_transfers (id),
    line_no integer NOT NULL CONSTRAINT inventory_transfer_lines_no CHECK (line_no >= 1),
    item_id uuid NOT NULL REFERENCES public.inventory_items (id),
    lot_id uuid REFERENCES public.inventory_lots (id),
    quantity integer NOT NULL CONSTRAINT inventory_transfer_lines_quantity CHECK (quantity > 0),
    received integer NOT NULL DEFAULT 0
        CONSTRAINT inventory_transfer_lines_received CHECK (received BETWEEN 0 AND quantity),
    serials jsonb NOT NULL DEFAULT '[]'::jsonb,
    CONSTRAINT inventory_transfer_lines_one_no UNIQUE (transfer_id, line_no)
);
CREATE INDEX inventory_transfer_lines_item_idx
    ON public.inventory_transfer_lines (tenant_id, item_id);

ALTER TABLE public.inventory_serials
    ADD COLUMN transfer_id uuid REFERENCES public.inventory_transfers (id);
ALTER TABLE public.inventory_serials DROP CONSTRAINT inventory_serials_status;
ALTER TABLE public.inventory_serials ADD CONSTRAINT inventory_serials_status
    CHECK (status IN ('in_stock', 'allocated', 'delivered', 'written_off', 'in_transit'));
ALTER TABLE public.inventory_serials DROP CONSTRAINT inventory_serials_order;
ALTER TABLE public.inventory_serials ADD CONSTRAINT inventory_serials_order
    CHECK (status <> 'allocated' OR order_id IS NOT NULL OR transfer_id IS NOT NULL);
ALTER TABLE public.inventory_serials ADD CONSTRAINT inventory_serials_transit
    CHECK (status <> 'in_transit' OR transfer_id IS NOT NULL);

ALTER TABLE public.inventory_movements
    ADD COLUMN transfer_id uuid REFERENCES public.inventory_transfers (id);
ALTER TABLE public.inventory_movements DROP CONSTRAINT inventory_movements_kind;
ALTER TABLE public.inventory_movements ADD CONSTRAINT inventory_movements_kind
    CHECK (kind IN {_KINDS});
ALTER TABLE public.inventory_movements ADD CONSTRAINT inventory_movements_transfer
    CHECK (kind NOT IN ('transfer_out', 'transfer_in') OR transfer_id IS NOT NULL);
CREATE INDEX inventory_movements_transfer_idx
    ON public.inventory_movements (tenant_id, transfer_id) WHERE transfer_id IS NOT NULL;

CREATE TABLE public.inventory_par_levels (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    item_id uuid NOT NULL REFERENCES public.inventory_items (id),
    location_id uuid NOT NULL REFERENCES public.inventory_locations (id),
    minimum integer NOT NULL CONSTRAINT inventory_par_levels_minimum CHECK (minimum >= 0),
    maximum integer NOT NULL
        CONSTRAINT inventory_par_levels_maximum CHECK (maximum >= 1 AND maximum >= minimum),
    alerted_at timestamptz,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT inventory_par_levels_once UNIQUE (tenant_id, item_id, location_id)
);

CREATE TABLE public.inventory_changes (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    record_kind text NOT NULL CONSTRAINT inventory_changes_kind
        CHECK (record_kind IN ('item', 'location', 'par_level')),
    record_id uuid NOT NULL,
    at timestamptz NOT NULL,
    action text NOT NULL CONSTRAINT inventory_changes_action
        CHECK (action IN ('added', 'changed', 'removed')),
    fields jsonb NOT NULL,
    by_user uuid,
    by_module text NOT NULL DEFAULT ''
);
CREATE INDEX inventory_changes_record_idx
    ON public.inventory_changes (tenant_id, record_id, at DESC, seq DESC);

CREATE FUNCTION public.inventory_changes_kept() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'a change in the history cannot be changed or removed'
        USING ERRCODE = 'restrict_violation';
END;
$$;
CREATE TRIGGER inventory_changes_kept
    BEFORE UPDATE OR DELETE ON public.inventory_changes
    FOR EACH ROW EXECUTE FUNCTION public.inventory_changes_kept();

CREATE TABLE public.payables_vendor_items (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    vendor_id uuid NOT NULL REFERENCES public.payables_vendors (id),
    item_id uuid NOT NULL,
    vendor_part_number text NOT NULL DEFAULT '',
    unit_cost bigint NOT NULL CONSTRAINT payables_vendor_items_cost CHECK (unit_cost >= 0),
    currency text NOT NULL
        CONSTRAINT payables_vendor_items_currency CHECK (currency ~ '^[A-Z]{{3}}$'),
    minimum_order integer NOT NULL DEFAULT 1
        CONSTRAINT payables_vendor_items_minimum CHECK (minimum_order >= 1),
    preferred boolean NOT NULL DEFAULT false,
    active boolean NOT NULL DEFAULT true,
    notes text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    CONSTRAINT payables_vendor_items_once UNIQUE (tenant_id, vendor_id, item_id)
);
CREATE UNIQUE INDEX payables_vendor_items_one_preferred
    ON public.payables_vendor_items (tenant_id, item_id) WHERE preferred AND active;
CREATE INDEX payables_vendor_items_item_idx
    ON public.payables_vendor_items (tenant_id, item_id);

ALTER TABLE public.payables_po_lines
    ADD COLUMN vendor_part_number text NOT NULL DEFAULT '';

ALTER TABLE public.payables_purchase_orders
    ADD COLUMN sent_via text NOT NULL DEFAULT ''
        CONSTRAINT payables_purchase_orders_sent_via
        CHECK (sent_via IN ('', 'email', 'edi', 'portal', 'other')),
    ADD COLUMN sent_to text NOT NULL DEFAULT '',
    ADD COLUMN sent_reference text NOT NULL DEFAULT '',
    ADD COLUMN tracking jsonb NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN copied_from uuid REFERENCES public.payables_purchase_orders (id);
CREATE INDEX payables_po_lines_item_idx
    ON public.payables_po_lines (tenant_id, item_id) WHERE item_id IS NOT NULL;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
