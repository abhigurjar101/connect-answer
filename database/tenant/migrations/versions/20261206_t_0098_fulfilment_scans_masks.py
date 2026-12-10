"""Fulfilment: serial and lot scans on a delivery, per-item scan settings, candidate masks.

Orders (`modules/orders`, `application/fulfilment.py`):

- `orders_delivery_scans` (new): each barcode scanned for an order's delivery (GS1/UDI,
  HIBCC or a plain serial), with what it was matched to, the device identifier, serial,
  lot and dates it carries, the AccessGUDID record when one was found, and the warnings a
  person saw and kept it anyway. A scan kept by mistake is removed with a reason, never
  deleted.
- `orders_fulfilment_items` (new): what the organization asks of a stock item at
  fulfilment: "serial required" or "lot required" (delivery then waits for each unit's
  scan) and the device identifiers (GTINs) its barcodes carry. Without a row nothing is
  asked, so every existing delivery works as before.
- `orders_mask_selections` (new): the mask a person picked for a CPAP or BiPAP order from
  the candidates, with where it ranked and the fitting rules' version. It never changes the
  order's items.

Revision ID: t_0098
Revises: t_0097
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0098"
down_revision: str | None = "t_0097"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ORDERS = """
CREATE TABLE public.orders_delivery_scans (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    order_item_id uuid,
    inventory_item_id uuid,
    raw text NOT NULL CONSTRAINT orders_delivery_scans_raw
        CHECK (raw <> '' AND char_length(raw) <= 200),
    kind text NOT NULL CONSTRAINT orders_delivery_scans_kind
        CHECK (kind IN ('gs1', 'hibcc', 'plain')),
    device_identifier text NOT NULL DEFAULT '',
    serial text NOT NULL DEFAULT '',
    lot text NOT NULL DEFAULT '',
    expires_on date,
    made_on date,
    device jsonb,
    warnings text[] NOT NULL DEFAULT '{}',
    status text NOT NULL CONSTRAINT orders_delivery_scans_status
        CHECK (status IN ('kept', 'removed')),
    source text NOT NULL CONSTRAINT orders_delivery_scans_source
        CHECK (source IN ('web', 'mobile')),
    scanned_at timestamptz NOT NULL,
    scanned_by uuid,
    removed_at timestamptz,
    removed_by uuid,
    remove_reason text NOT NULL DEFAULT '',
    CONSTRAINT orders_delivery_scans_removed
        CHECK (status = 'kept' OR (removed_at IS NOT NULL AND remove_reason <> ''))
);
CREATE INDEX orders_delivery_scans_order_idx
    ON public.orders_delivery_scans (tenant_id, order_id, scanned_at);
CREATE INDEX orders_delivery_scans_serial_idx
    ON public.orders_delivery_scans (tenant_id, serial)
    WHERE serial <> '' AND status = 'kept';

CREATE TABLE public.orders_fulfilment_items (
    tenant_id uuid NOT NULL,
    item_id uuid NOT NULL,
    serial_required boolean NOT NULL DEFAULT false,
    lot_required boolean NOT NULL DEFAULT false,
    device_identifiers text[] NOT NULL DEFAULT '{}',
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, item_id),
    CONSTRAINT orders_fulfilment_items_one CHECK (NOT (serial_required AND lot_required))
);

CREATE TABLE public.orders_mask_selections (
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    style text NOT NULL CONSTRAINT orders_mask_selections_style
        CHECK (style IN ('nasal', 'nasal_pillows', 'full_face', 'chin_strap')),
    code text NOT NULL CONSTRAINT orders_mask_selections_code CHECK (code <> ''),
    size text NOT NULL DEFAULT '',
    inventory_item_id uuid,
    note text NOT NULL DEFAULT '',
    rank integer NOT NULL DEFAULT 0,
    rules_version text NOT NULL,
    selected_at timestamptz NOT NULL,
    selected_by uuid,
    PRIMARY KEY (tenant_id, order_id)
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_ORDERS)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
