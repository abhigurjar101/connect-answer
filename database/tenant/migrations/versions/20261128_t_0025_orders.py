"""Orders and their items move to the new `orders` module (wave 1, step 8).

`intake_orders` becomes `orders_orders`, with its key, checks and indexes renamed:
`patient_id` is `contact_id`, `state` is `status` (now open, on hold, completed or
cancelled), `physician_name` and `physician_npi` are `prescriber_name` and
`prescriber_npi`, and `private_sealed` is `medical_sealed`, the sealed medical part (each
item's diagnoses and notes, the medical necessity, and the details Intake keeps sealed with
the order). The sealed values stay bound to "intake_orders", where they were first written,
so every order sealed before the move opens unchanged. New: the order type and date needed
as plain columns (filled here from an order saved before sealing; an order sealed before
gets them on its next save), the branch, self pay, `updated_at`, `status_changed_at`, who
made and changed it, `source` (every order so far was made by the Intake employee) and
`legacy_id`. The plain `items` and `details` columns are kept, renamed, only for an order
saved before its medical part was sealed; they are emptied on its next save.

The items were a list inside the order; each becomes a row of the new `orders_items`, at
its place in the list, with its code, quantity, charge, whether it needs an authorization,
rental or purchase and its modifiers. Their diagnoses and notes stay in the medical part.

What only Intake uses (new setup or resupply, the signed date, the payer, the
authorization number and end date, whether its end was flagged, and what the Same or
Similar check found) moves into Intake's own new `intake_order_facts`, one row per order,
with the expiry index. The keys from `intake_cases` to the orders are dropped: no module's
table points into another's.

New: `orders_status_history`, one line per status move (from, to, who or which module,
when, why), with a first line for every order kept; `orders_check_settings`, which checks
apply per order type and status, and with what severity; and `orders_counters`, the order
number series, which takes over Intake's "ORD" series so numbers carry on.

The order type list now belongs to orders, so a client's saved values for it move from the
owner "intake" to "orders" in `reference_lists`. Only development data exists.

Revision ID: t_0025
Revises: t_0024
Create Date: 2026-11-28
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0025"
down_revision: str | None = "t_0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUSES = "('open', 'on_hold', 'done', 'cancelled')"

_FACTS = """
CREATE TABLE public.intake_order_facts (
    order_id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    new_setup boolean NOT NULL DEFAULT false,
    signed_date text NOT NULL DEFAULT '',
    payer_id text NOT NULL DEFAULT '',
    authorization_number text NOT NULL DEFAULT '',
    authorization_expires text NOT NULL DEFAULT '',
    expiry_alerted boolean NOT NULL DEFAULT false,
    same_similar text NOT NULL DEFAULT ''
);
INSERT INTO public.intake_order_facts (
    order_id, tenant_id, new_setup, signed_date, payer_id, authorization_number,
    authorization_expires, expiry_alerted, same_similar
)
SELECT id, tenant_id, new_setup, signed_date, payer_id, authorization_number,
       authorization_expires, expiry_alerted, same_similar
FROM public.intake_orders;
CREATE INDEX intake_order_facts_expiring_idx
    ON public.intake_order_facts (tenant_id, authorization_expires)
    WHERE authorization_expires <> '' AND expiry_alerted IS FALSE;
"""

_ORDERS = f"""
ALTER TABLE public.intake_cases DROP CONSTRAINT IF EXISTS intake_cases_order_id_fkey;
ALTER TABLE public.intake_cases DROP CONSTRAINT IF EXISTS intake_cases_filed_on_fkey;
DROP INDEX IF EXISTS public.intake_orders_expiring_idx;

ALTER TABLE public.intake_orders RENAME TO orders_orders;
ALTER TABLE public.orders_orders RENAME CONSTRAINT intake_orders_pkey TO orders_orders_pkey;
ALTER TABLE public.orders_orders
    RENAME CONSTRAINT intake_orders_number_unique TO orders_orders_number_unique;
ALTER TABLE public.orders_orders DROP CONSTRAINT intake_orders_state;
ALTER INDEX public.intake_orders_patient_idx RENAME TO orders_orders_contact_idx;
ALTER INDEX public.intake_orders_recent_idx RENAME TO orders_orders_recent_idx;

ALTER TABLE public.orders_orders RENAME COLUMN patient_id TO contact_id;
ALTER TABLE public.orders_orders RENAME COLUMN state TO status;
ALTER TABLE public.orders_orders RENAME COLUMN physician_name TO prescriber_name;
ALTER TABLE public.orders_orders RENAME COLUMN physician_npi TO prescriber_npi;
ALTER TABLE public.orders_orders RENAME COLUMN private_sealed TO medical_sealed;
ALTER TABLE public.orders_orders RENAME COLUMN items TO items_before_seal;
ALTER TABLE public.orders_orders RENAME COLUMN details TO details_before_seal;
ALTER TABLE public.orders_orders
    ADD CONSTRAINT orders_orders_status CHECK (status IN {_STATUSES}),
    ADD COLUMN order_type text NOT NULL DEFAULT '',
    ADD COLUMN branch_id uuid,
    ADD COLUMN needed_date text NOT NULL DEFAULT '',
    ADD COLUMN self_pay boolean NOT NULL DEFAULT false,
    ADD COLUMN updated_at timestamptz,
    ADD COLUMN status_changed_at timestamptz,
    ADD COLUMN created_by uuid,
    ADD COLUMN updated_by uuid,
    ADD COLUMN source text NOT NULL DEFAULT 'intake'
        CONSTRAINT orders_orders_source CHECK (source IN ('person', 'intake', 'legacy')),
    ADD COLUMN legacy_id text;
UPDATE public.orders_orders SET updated_at = created_at, status_changed_at = created_at;
UPDATE public.orders_orders
    SET order_type = COALESCE(details_before_seal->>'order_type', ''),
        needed_date = COALESCE(details_before_seal->>'date_needed', '')
    WHERE medical_sealed IS NULL;
ALTER TABLE public.orders_orders
    ALTER COLUMN updated_at SET NOT NULL,
    ALTER COLUMN items_before_seal SET DEFAULT '[]',
    ALTER COLUMN details_before_seal SET DEFAULT '{{}}',
    ALTER COLUMN source DROP DEFAULT,
    DROP COLUMN new_setup,
    DROP COLUMN signed_date,
    DROP COLUMN payer_id,
    DROP COLUMN authorization_number,
    DROP COLUMN authorization_expires,
    DROP COLUMN expiry_alerted,
    DROP COLUMN same_similar;
CREATE INDEX orders_orders_status_idx
    ON public.orders_orders (tenant_id, status, created_at DESC);
CREATE INDEX orders_orders_type_idx
    ON public.orders_orders (tenant_id, order_type, created_at DESC);
"""

_ITEMS = """
CREATE TABLE public.orders_items (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL REFERENCES public.orders_orders (id),
    position integer NOT NULL CONSTRAINT orders_items_position_check CHECK (position >= 0),
    code text NOT NULL,
    quantity integer NOT NULL DEFAULT 1 CONSTRAINT orders_items_quantity CHECK (quantity >= 1),
    charge_cents integer
        CONSTRAINT orders_items_charge CHECK (charge_cents IS NULL OR charge_cents >= 0),
    authorization_required boolean,
    price_type text NOT NULL DEFAULT '',
    modifiers jsonb NOT NULL DEFAULT '[]',
    source text NOT NULL
        CONSTRAINT orders_items_source CHECK (source IN ('person', 'intake', 'legacy')),
    legacy_id text,
    CONSTRAINT orders_items_position UNIQUE (order_id, position)
);
CREATE INDEX orders_items_order_idx ON public.orders_items (tenant_id, order_id);

INSERT INTO public.orders_items (
    id, tenant_id, order_id, position, code, quantity, charge_cents, authorization_required,
    price_type, modifiers, source
)
SELECT gen_random_uuid(), o.tenant_id, o.id, (line.ord - 1)::integer,
       upper(COALESCE(line.value->>'hcpcs', '')),
       GREATEST(COALESCE((line.value->>'units')::integer, 1), 1),
       (line.value->>'charge_cents')::integer,
       (line.value->>'authorization_required')::boolean,
       COALESCE(line.value->>'price_type', ''),
       COALESCE(line.value->'modifiers', '[]'::jsonb),
       'intake'
FROM public.orders_orders AS o
CROSS JOIN LATERAL jsonb_array_elements(o.items_before_seal) WITH ORDINALITY AS line(value, ord);

-- The plain part of each item is in its row now; an order sealed before keeps nothing else
-- there. One saved before sealing keeps its list for the diagnoses and notes it holds.
UPDATE public.orders_orders SET items_before_seal = '[]' WHERE medical_sealed IS NOT NULL;
"""

_NEW = f"""
CREATE TABLE public.orders_status_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL REFERENCES public.orders_orders (id),
    from_status text CONSTRAINT orders_status_history_from
        CHECK (from_status IS NULL OR from_status IN {_STATUSES}),
    to_status text NOT NULL CONSTRAINT orders_status_history_to CHECK (to_status IN {_STATUSES}),
    at timestamptz NOT NULL,
    by_user uuid,
    by_module text NOT NULL DEFAULT '',
    reason text NOT NULL DEFAULT ''
);
CREATE INDEX orders_status_history_order_idx
    ON public.orders_status_history (tenant_id, order_id, at);
INSERT INTO public.orders_status_history (id, tenant_id, order_id, from_status, to_status, at,
                                          by_module)
SELECT gen_random_uuid(), tenant_id, id, NULL, status, created_at, 'intake'
FROM public.orders_orders;

CREATE TABLE public.orders_check_settings (
    tenant_id uuid NOT NULL,
    order_type text NOT NULL,
    status text NOT NULL CONSTRAINT orders_check_settings_status CHECK (status IN {_STATUSES}),
    checks jsonb NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, order_type, status)
);

CREATE TABLE public.orders_counters (
    tenant_id uuid PRIMARY KEY,
    value bigint NOT NULL
);
INSERT INTO public.orders_counters (tenant_id, value)
SELECT tenant_id, value FROM public.intake_counters WHERE prefix = 'ORD';
DELETE FROM public.intake_counters WHERE prefix = 'ORD';
"""

_LISTS = """
UPDATE public.reference_lists SET owner = 'orders' WHERE owner = 'intake' AND key = 'order_type';
"""

_SQL = _FACTS + _ORDERS + _ITEMS + _NEW + _LISTS


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
