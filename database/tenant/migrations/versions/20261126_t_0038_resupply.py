"""Resupply (wave 5, step 1): programs, enrolments, cycles and their history.

New tables, all named for the module; nothing moves from Intake, which keeps no resupply
records:

- `resupply_programs` and `resupply_program_items`: the items a client refills, the days
  between two deliveries, the usual and the most quantity, how far ahead and how often the
  contact is asked, and whether a policy must be in force.
- `resupply_enrolments` and `resupply_enrolment_items`: a contact in a program with the
  order the equipment came on (no key into `orders`), active, paused or stopped, and each
  item's own date. One enrolment of a contact per program that is not stopped.
- `resupply_enrolment_history` and `resupply_cycle_history`: every status move, only ever
  added.
- `resupply_cycles` and `resupply_cycle_items`: one round of asking, the confirmation (the
  new address and the insurance note sealed) and the order it made. The database holds
  one live cycle per enrolment, an order only after a recorded confirmation, `ordered`
  exactly when an order is named, and one cycle per order.

Orders may now be made by resupply (`source` "resupply"), and `workqueue_items` raised by
it. Forward-only.

Revision ID: t_0038
Revises: t_0037
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0038"
down_revision: str | None = "t_0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SOURCE = "CHECK (source IN ('person', 'legacy'))"
_ENROLMENT = "('active', 'paused', 'stopped')"
_CYCLE = (
    "('open', 'asking', 'escalated', 'confirmed', 'ordered', 'declined', 'not_now', 'cancelled')"
)
_LIVE = "('open', 'asking', 'escalated', 'confirmed')"

_SQL = f"""
CREATE TABLE public.resupply_programs (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL,
    order_type text NOT NULL DEFAULT '',
    lead_days integer NOT NULL
        CONSTRAINT resupply_programs_lead CHECK (lead_days BETWEEN 0 AND 60),
    attempts integer NOT NULL
        CONSTRAINT resupply_programs_attempts CHECK (attempts BETWEEN 1 AND 10),
    attempt_gap_days integer NOT NULL
        CONSTRAINT resupply_programs_gap CHECK (attempt_gap_days BETWEEN 1 AND 30),
    not_now_days integer NOT NULL
        CONSTRAINT resupply_programs_not_now CHECK (not_now_days BETWEEN 1 AND 180),
    requires_policy boolean NOT NULL DEFAULT false,
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    updated_by uuid,
    source text NOT NULL CONSTRAINT resupply_programs_source {_SOURCE},
    legacy_id text
);
CREATE INDEX resupply_programs_name_idx ON public.resupply_programs (tenant_id, active, name);

CREATE TABLE public.resupply_program_items (
    program_id uuid NOT NULL REFERENCES public.resupply_programs (id),
    tenant_id uuid NOT NULL,
    position smallint NOT NULL,
    code text NOT NULL,
    label text NOT NULL,
    every_days integer NOT NULL
        CONSTRAINT resupply_program_items_every CHECK (every_days BETWEEN 1 AND 730),
    quantity integer NOT NULL
        CONSTRAINT resupply_program_items_quantity CHECK (quantity BETWEEN 1 AND 999),
    max_quantity integer NOT NULL,
    CONSTRAINT resupply_program_items_pkey PRIMARY KEY (program_id, code),
    CONSTRAINT resupply_program_items_most CHECK (max_quantity BETWEEN quantity AND 999)
);

CREATE TABLE public.resupply_enrolments (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    program_id uuid NOT NULL REFERENCES public.resupply_programs (id),
    contact_id uuid NOT NULL,
    order_id uuid,
    branch_id uuid,
    status text NOT NULL CONSTRAINT resupply_enrolments_status CHECK (status IN {_ENROLMENT}),
    status_reason text NOT NULL DEFAULT '',
    started_on date NOT NULL,
    next_due_on date,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    updated_by uuid,
    source text NOT NULL CONSTRAINT resupply_enrolments_source {_SOURCE},
    legacy_id text,
    CONSTRAINT resupply_enrolments_reason
        CHECK (status = 'active' OR status_reason <> '')
);
CREATE UNIQUE INDEX resupply_enrolments_one_per_program
    ON public.resupply_enrolments (tenant_id, program_id, contact_id)
    WHERE status <> 'stopped';
CREATE INDEX resupply_enrolments_due_idx
    ON public.resupply_enrolments (tenant_id, status, next_due_on);
CREATE INDEX resupply_enrolments_contact_idx
    ON public.resupply_enrolments (tenant_id, contact_id);
CREATE INDEX resupply_enrolments_order_idx
    ON public.resupply_enrolments (tenant_id, order_id) WHERE order_id IS NOT NULL;

CREATE TABLE public.resupply_enrolment_items (
    enrolment_id uuid NOT NULL REFERENCES public.resupply_enrolments (id),
    tenant_id uuid NOT NULL,
    position smallint NOT NULL,
    code text NOT NULL,
    not_before date,
    CONSTRAINT resupply_enrolment_items_pkey PRIMARY KEY (enrolment_id, code)
);

CREATE TABLE public.resupply_enrolment_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    enrolment_id uuid NOT NULL REFERENCES public.resupply_enrolments (id),
    at timestamptz NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    from_status text,
    to_status text NOT NULL
        CONSTRAINT resupply_enrolment_history_to CHECK (to_status IN {_ENROLMENT}),
    origin text NOT NULL
        CONSTRAINT resupply_enrolment_history_origin CHECK (origin IN ('person', 'system')),
    by_user uuid,
    reason text NOT NULL DEFAULT ''
);
CREATE INDEX resupply_enrolment_history_idx
    ON public.resupply_enrolment_history (tenant_id, enrolment_id, at, seq);

CREATE TABLE public.resupply_cycles (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    enrolment_id uuid NOT NULL REFERENCES public.resupply_enrolments (id),
    program_id uuid NOT NULL REFERENCES public.resupply_programs (id),
    contact_id uuid NOT NULL,
    branch_id uuid,
    status text NOT NULL CONSTRAINT resupply_cycles_status CHECK (status IN {_CYCLE}),
    due_on date NOT NULL,
    attempts integer NOT NULL DEFAULT 0
        CONSTRAINT resupply_cycles_attempts CHECK (attempts BETWEEN 0 AND 10),
    last_attempt_at timestamptz,
    escalated_at timestamptz,
    confirmed_at timestamptz,
    confirmed_by text
        CONSTRAINT resupply_cycles_confirmed_by CHECK (confirmed_by IN ('person', 'contact')),
    confirmed_by_user uuid,
    confirmed_reference text NOT NULL DEFAULT '',
    address_changed boolean NOT NULL DEFAULT false,
    new_address_sealed bytea,
    insurance_changed boolean NOT NULL DEFAULT false,
    insurance_note_sealed bytea,
    order_id uuid,
    next_on date,
    outcome_reason text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    source text NOT NULL CONSTRAINT resupply_cycles_source {_SOURCE},
    legacy_id text,
    CONSTRAINT resupply_cycles_confirmation
        CHECK ((confirmed_at IS NULL) = (confirmed_by IS NULL)),
    CONSTRAINT resupply_cycles_order_needs_confirmation
        CHECK (order_id IS NULL OR confirmed_at IS NOT NULL),
    CONSTRAINT resupply_cycles_ordered CHECK ((status = 'ordered') = (order_id IS NOT NULL)),
    CONSTRAINT resupply_cycles_staff_named
        CHECK (confirmed_by IS DISTINCT FROM 'person' OR confirmed_by_user IS NOT NULL)
);
CREATE UNIQUE INDEX resupply_cycles_one_live
    ON public.resupply_cycles (tenant_id, enrolment_id) WHERE status IN {_LIVE};
CREATE UNIQUE INDEX resupply_cycles_one_per_order
    ON public.resupply_cycles (tenant_id, order_id) WHERE order_id IS NOT NULL;
CREATE INDEX resupply_cycles_due_idx ON public.resupply_cycles (tenant_id, status, due_on);
CREATE INDEX resupply_cycles_contact_idx ON public.resupply_cycles (tenant_id, contact_id);

CREATE TABLE public.resupply_cycle_items (
    cycle_id uuid NOT NULL REFERENCES public.resupply_cycles (id),
    tenant_id uuid NOT NULL,
    position smallint NOT NULL,
    code text NOT NULL,
    label text NOT NULL,
    eligible_on date NOT NULL,
    due_on date NOT NULL,
    quantity integer NOT NULL,
    max_quantity integer NOT NULL,
    confirmed_quantity integer,
    CONSTRAINT resupply_cycle_items_pkey PRIMARY KEY (cycle_id, code),
    CONSTRAINT resupply_cycle_items_not_early CHECK (due_on >= eligible_on),
    CONSTRAINT resupply_cycle_items_most
        CHECK (confirmed_quantity IS NULL OR confirmed_quantity BETWEEN 0 AND max_quantity)
);

CREATE TABLE public.resupply_cycle_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    cycle_id uuid NOT NULL REFERENCES public.resupply_cycles (id),
    at timestamptz NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    from_status text,
    to_status text NOT NULL CONSTRAINT resupply_cycle_history_to CHECK (to_status IN {_CYCLE}),
    origin text NOT NULL
        CONSTRAINT resupply_cycle_history_origin CHECK (origin IN ('person', 'system', 'contact')),
    by_user uuid,
    reason text NOT NULL DEFAULT ''
);
CREATE INDEX resupply_cycle_history_idx
    ON public.resupply_cycle_history (tenant_id, cycle_id, at, seq);

CREATE FUNCTION public.resupply_history_kept() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'a history line cannot be changed' USING ERRCODE = 'restrict_violation';
END;
$$;
CREATE TRIGGER resupply_enrolment_history_kept
    BEFORE UPDATE OR DELETE ON public.resupply_enrolment_history
    FOR EACH ROW EXECUTE FUNCTION public.resupply_history_kept();
CREATE TRIGGER resupply_cycle_history_kept
    BEFORE UPDATE OR DELETE ON public.resupply_cycle_history
    FOR EACH ROW EXECUTE FUNCTION public.resupply_history_kept();

ALTER TABLE public.orders_orders DROP CONSTRAINT orders_orders_source;
ALTER TABLE public.orders_orders ADD CONSTRAINT orders_orders_source
    CHECK (source IN ('person', 'intake', 'resupply', 'legacy'));
ALTER TABLE public.orders_items DROP CONSTRAINT orders_items_source;
ALTER TABLE public.orders_items ADD CONSTRAINT orders_items_source
    CHECK (source IN ('person', 'intake', 'resupply', 'legacy'));

ALTER TABLE public.workqueue_items DROP CONSTRAINT workqueue_items_source;
ALTER TABLE public.workqueue_items ADD CONSTRAINT workqueue_items_source
    CHECK (source IN ('person', 'intake', 'orders', 'scheduling', 'inventory', 'billing',
                      'resupply', 'legacy'));
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
