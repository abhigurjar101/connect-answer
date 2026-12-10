"""Shipments (wave 3, step 3), kept by `orders`: an order shipped by a carrier's label or
through a fulfilment partner.

New tables, nothing renamed:

- `orders_shipments`: one per shipment of an order (by carrier or partner), its carrier,
  service, tracking number, partner reference, status, rate, the label (a document, kept by
  `documents`), the address it goes to (sealed), when it was delivered and who signed, when
  tracking last asked and how many times in a row it failed, `source` and `legacy_id`. A
  tracking number once per carrier; one live shipment per order.
- `orders_shipment_packages`: its packages (weight and size).
- `orders_shipment_history`: every status move, with when, who and what the carrier said.

Revision ID: t_0033
Revises: t_0032
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0033"
down_revision: str | None = "t_0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUSES = (
    "('label_created', 'sent_to_partner', 'in_transit', 'out_for_delivery', 'delivered',"
    " 'exception', 'returned', 'voided', 'cancelled')"
)

_SQL = f"""
CREATE TABLE public.orders_shipments (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL REFERENCES public.orders_orders (id),
    via text NOT NULL CONSTRAINT orders_shipments_via CHECK (via IN ('carrier', 'partner')),
    status text NOT NULL CONSTRAINT orders_shipments_status CHECK (status IN {_STATUSES}),
    carrier text NOT NULL DEFAULT '',
    service text NOT NULL DEFAULT '',
    tracking_number text NOT NULL DEFAULT '',
    partner_ref text NOT NULL DEFAULT '',
    rate_cents integer CONSTRAINT orders_shipments_rate CHECK (rate_cents >= 0),
    label_document_id uuid,
    ship_to_sealed bytea NOT NULL,
    delivered_at timestamptz,
    signed_by text NOT NULL DEFAULT '',
    detail text NOT NULL DEFAULT '',
    last_tracked_at timestamptz,
    track_failures integer NOT NULL DEFAULT 0,
    created_by uuid,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    source text NOT NULL CONSTRAINT orders_shipments_source CHECK (source IN ('person', 'legacy')),
    legacy_id text,
    CONSTRAINT orders_shipments_carrier_label
        CHECK (via <> 'carrier' OR tracking_number <> ''),
    CONSTRAINT orders_shipments_partner_ref CHECK (via <> 'partner' OR partner_ref <> ''),
    CONSTRAINT orders_shipments_delivered
        CHECK ((status = 'delivered') = (delivered_at IS NOT NULL))
);
CREATE UNIQUE INDEX orders_shipments_tracking_unique
    ON public.orders_shipments (tenant_id, carrier, tracking_number) WHERE tracking_number <> '';
CREATE UNIQUE INDEX orders_shipments_one_live
    ON public.orders_shipments (tenant_id, order_id)
    WHERE status IN ('label_created', 'sent_to_partner', 'in_transit', 'out_for_delivery',
                     'exception');
CREATE INDEX orders_shipments_order_idx ON public.orders_shipments (tenant_id, order_id);
CREATE INDEX orders_shipments_track_idx
    ON public.orders_shipments (tenant_id, last_tracked_at)
    WHERE status IN ('label_created', 'sent_to_partner', 'in_transit', 'out_for_delivery',
                     'exception');

CREATE TABLE public.orders_shipment_packages (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    shipment_id uuid NOT NULL REFERENCES public.orders_shipments (id),
    position integer NOT NULL,
    weight_grams integer NOT NULL
        CONSTRAINT orders_shipment_packages_weight CHECK (weight_grams BETWEEN 1 AND 70000),
    length_mm integer NOT NULL DEFAULT 0,
    width_mm integer NOT NULL DEFAULT 0,
    height_mm integer NOT NULL DEFAULT 0,
    reference text NOT NULL DEFAULT '',
    CONSTRAINT orders_shipment_packages_position UNIQUE (shipment_id, position)
);

CREATE TABLE public.orders_shipment_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    shipment_id uuid NOT NULL REFERENCES public.orders_shipments (id),
    at timestamptz NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    from_status text,
    to_status text NOT NULL CONSTRAINT orders_shipment_history_to CHECK (to_status IN {_STATUSES}),
    detail text NOT NULL DEFAULT '',
    by_user uuid,
    by_module text NOT NULL DEFAULT ''
);
CREATE INDEX orders_shipment_history_idx
    ON public.orders_shipment_history (tenant_id, shipment_id, at, seq);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
