"""Orders: forms and printables, the order's own insurance, and copy, split, pickup,
exchange, assignment and approval.

On `orders_orders`, new columns (every existing order keeps its meaning through the
defaults): `assignee_id` (who works it), `purpose` (delivery, pickup or exchange),
`from_order_id` and `made_from` (the order it was copied, split, picked up or exchanged
from), `split_count` (child orders split from it), and the approval (`approval` empty,
pending, approved or rejected, with who decided, when and a note).

New tables, all named for the module:

- `orders_type_settings`: per order type, whether its orders need an approval.
- `orders_form_templates`: a client's wording for one kind of form per order type (empty
  type: every type), whether it is required, takes a signature, and the document kind.
- `orders_forms`: each form printed from an order, its document (kept by `documents`, no
  key), the SHA-256 of the print, and its signature (the signer's name sealed) or voiding.
- `orders_policies`: the contact's policies an order bills, by rank (1 primary, 2
  secondary, 3 tertiary), with the payer and plan as chosen. The policy is `coverage`'s,
  by id with no key; no member id is kept.
- `orders_completions`: what an order billed and charged each time it was completed. Only
  added.

Forward-only.

Revision ID: t_0069
Revises: t_0068
Create Date: 2026-12-02
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0069"
down_revision: str | None = "t_0066"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS = (
    "('delivery_ticket', 'pickup_ticket', 'abn', 'aob', 'consent', 'order_form', 'barcode_label')"
)

_SQL = f"""
ALTER TABLE public.orders_orders
    ADD COLUMN assignee_id uuid,
    ADD COLUMN purpose text NOT NULL DEFAULT 'delivery'
        CONSTRAINT orders_orders_purpose CHECK (purpose IN ('delivery', 'pickup', 'exchange')),
    ADD COLUMN from_order_id uuid,
    ADD COLUMN made_from text NOT NULL DEFAULT ''
        CONSTRAINT orders_orders_made_from
        CHECK (made_from IN ('', 'copy', 'split', 'pickup', 'exchange')),
    ADD COLUMN split_count integer NOT NULL DEFAULT 0
        CONSTRAINT orders_orders_split_count CHECK (split_count >= 0),
    ADD COLUMN approval text NOT NULL DEFAULT ''
        CONSTRAINT orders_orders_approval
        CHECK (approval IN ('', 'pending', 'approved', 'rejected')),
    ADD COLUMN approval_by uuid,
    ADD COLUMN approval_at timestamptz,
    ADD COLUMN approval_note text NOT NULL DEFAULT '';
ALTER TABLE public.orders_orders
    ADD CONSTRAINT orders_orders_made_from_order
    CHECK ((made_from = '') = (from_order_id IS NULL));
CREATE INDEX orders_orders_assignee_idx
    ON public.orders_orders (tenant_id, assignee_id) WHERE assignee_id IS NOT NULL;
CREATE INDEX orders_orders_approval_idx
    ON public.orders_orders (tenant_id, approval) WHERE approval = 'pending';
CREATE INDEX orders_orders_from_idx
    ON public.orders_orders (tenant_id, from_order_id) WHERE from_order_id IS NOT NULL;

CREATE TABLE public.orders_type_settings (
    tenant_id uuid NOT NULL,
    order_type text NOT NULL,
    approval_required boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, order_type)
);

CREATE TABLE public.orders_form_templates (
    tenant_id uuid NOT NULL,
    order_type text NOT NULL,
    kind text NOT NULL CONSTRAINT orders_form_templates_kind CHECK (kind IN {_KINDS}),
    title text NOT NULL,
    wording text NOT NULL,
    required boolean NOT NULL DEFAULT false,
    signature boolean NOT NULL DEFAULT true,
    document_kind text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, order_type, kind),
    CONSTRAINT orders_form_templates_label CHECK (kind <> 'barcode_label' OR NOT signature)
);

CREATE TABLE public.orders_forms (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL REFERENCES public.orders_orders (id),
    kind text NOT NULL CONSTRAINT orders_forms_kind CHECK (kind IN {_KINDS}),
    title text NOT NULL,
    status text NOT NULL
        CONSTRAINT orders_forms_status CHECK (status IN ('printed', 'signed', 'void')),
    document_id uuid NOT NULL,
    printed_sha256 text NOT NULL,
    printed_at timestamptz NOT NULL,
    printed_by uuid,
    signed_document_id uuid,
    signed_at timestamptz,
    signer_sealed bytea,
    signer_relation text NOT NULL DEFAULT '',
    witnessed_by uuid,
    drawn boolean NOT NULL DEFAULT false,
    voided_at timestamptz,
    voided_by uuid,
    void_reason text NOT NULL DEFAULT '',
    CONSTRAINT orders_forms_signed
        CHECK (status <> 'signed' OR (signed_document_id IS NOT NULL AND signed_at IS NOT NULL)),
    CONSTRAINT orders_forms_void CHECK (status <> 'void' OR voided_at IS NOT NULL)
);
CREATE INDEX orders_forms_order_idx ON public.orders_forms (tenant_id, order_id);

CREATE TABLE public.orders_policies (
    order_id uuid NOT NULL REFERENCES public.orders_orders (id),
    rank integer NOT NULL CONSTRAINT orders_policies_rank CHECK (rank BETWEEN 1 AND 3),
    tenant_id uuid NOT NULL,
    policy_id uuid NOT NULL,
    payer_id text NOT NULL DEFAULT '',
    payer_name text NOT NULL DEFAULT '',
    plan_name text NOT NULL DEFAULT '',
    defaulted boolean NOT NULL DEFAULT false,
    chosen_at timestamptz NOT NULL,
    chosen_by uuid,
    PRIMARY KEY (order_id, rank),
    CONSTRAINT orders_policies_once UNIQUE (order_id, policy_id)
);

CREATE TABLE public.orders_completions (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL REFERENCES public.orders_orders (id),
    completed_at timestamptz NOT NULL,
    completed_by uuid,
    self_pay boolean NOT NULL DEFAULT false,
    policies jsonb NOT NULL,
    lines jsonb NOT NULL,
    total_cents bigint NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY
);
CREATE INDEX orders_completions_order_idx
    ON public.orders_completions (tenant_id, order_id, seq DESC);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
