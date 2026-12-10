"""Classic parity: the fields the old billing screens show that the new API did not keep.

- `billing_claim_details`: one row a claim with what a biller types on the old claim page
  (date needed, audit status, the void reason type, the delay reason, the CMS-1500 boxes
  10, 10D, 24Ia and 24Jb, the eClaims attachment, zero on void, notes) and whether the
  claim is a letter of protection (LOP) claim.
- `billing_appeals` gains the audit's date, classification, DME MAC and case id.
- `billing_claim_batches` may be a saved batch (`draft`) sent later (`released`), with a
  description, the person it is assigned to, and who made, changed and sent it.
- `billing_deposits` gains the person it is assigned to, the day it is needed by and
  whether it holds money of cancelled orders.
- `billing_payments` gains the order a patient payment was taken for.
- `billing_remittances` gains the received file (835) it was read from.

Inventory (`modules/inventory`):

- `inventory_items.details`: the product's catalog details the old Product page kept
  (group, category, reference id, retail price, billing unit and quantity, reorder
  quantity, associated products, maintenance, description, video link), one JSON object.
- `inventory_serials.asset_number`: the client's own asset tag of a serial unit.
- `inventory_transfers.kind`, `assigned_to` and `route_on`: the transfer type, the
  scheduling resource that is to carry it (by id, no foreign key) and the day.

Payables (`modules/payables`), what the old Inventory screens show:

- `payables_record_details`: a vendor's company type, website, contact name and fax; a
  purchase order's branch, shipping terms and cost, ship-to warehouse and its note, billing
  address, returned and cancelled quantities per line, and each tracking number's carrier
  and note. One JSON object per record.
- `payables_detail_changes`: the change history of a purchase order's details, with the
  values before and after. Only added. A vendor's detail changes go to its audit in
  `payables_history` (which details changed, never their values).
- `payables_notes.kind` gains 'po' and 'purchase'.

Payables (`modules/payables`), what the old AP screens show:

- `payables_bills.patient_sealed`: whom an outside provider's invoice is for, as typed from
  it (first and last name, gender, date of birth, policy number), sealed JSON.
- `payables_bill_lines.modifiers`: a line's billing modifiers (two letters or digits each,
  at most four).
- `payables_payments.comments`: what the person recording a payment wrote.
- `payables_history.record_kind` gains 'vendor': a vendor's audit (added, which details
  changed, never their values).

Revision ID: t_0087
Revises: t_0086
Create Date: 2026-12-05
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0087"
down_revision: str | None = "t_0086"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.billing_claim_details (
    claim_id uuid PRIMARY KEY REFERENCES public.billing_claims (id),
    tenant_id uuid NOT NULL,
    date_needed date,
    audit_status text NOT NULL DEFAULT '',
    void_reason_type text NOT NULL DEFAULT '',
    delay_reason text NOT NULL DEFAULT '',
    box_10d text NOT NULL DEFAULT '',
    box_10 text NOT NULL DEFAULT '',
    box_24ia text NOT NULL DEFAULT '',
    box_24jb text NOT NULL DEFAULT '',
    eclaims_attachment boolean NOT NULL DEFAULT false,
    attachment_id text NOT NULL DEFAULT '',
    zero_on_void boolean NOT NULL DEFAULT false,
    notes text NOT NULL DEFAULT '',
    lop boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);
CREATE INDEX billing_claim_details_lop_idx
    ON public.billing_claim_details (tenant_id) WHERE lop;

ALTER TABLE public.billing_appeals
    ADD COLUMN audited_on date,
    ADD COLUMN classification text NOT NULL DEFAULT '',
    ADD COLUMN dme_mac text NOT NULL DEFAULT '',
    ADD COLUMN case_id text NOT NULL DEFAULT '';

ALTER TABLE public.billing_claim_batches DROP CONSTRAINT billing_claim_batches_status;
ALTER TABLE public.billing_claim_batches ADD CONSTRAINT billing_claim_batches_status
    CHECK (status IN ('sent', 'failed', 'draft', 'released'));
ALTER TABLE public.billing_claim_batches
    ADD COLUMN description text NOT NULL DEFAULT '',
    ADD COLUMN assigned_to uuid,
    ADD COLUMN created_by uuid,
    ADD COLUMN updated_at timestamptz,
    ADD COLUMN updated_by uuid,
    ADD COLUMN submitted_by uuid,
    ADD COLUMN submitted_at timestamptz;

ALTER TABLE public.billing_deposits
    ADD COLUMN assigned_to uuid,
    ADD COLUMN needed_on date,
    ADD COLUMN cancel_order boolean NOT NULL DEFAULT false;

ALTER TABLE public.billing_payments ADD COLUMN order_id uuid;

ALTER TABLE public.billing_remittances ADD COLUMN edi_file_id uuid;
"""


_INVENTORY_PARITY = """
ALTER TABLE public.inventory_items
    ADD COLUMN details jsonb NOT NULL DEFAULT '{}'::jsonb
        CONSTRAINT inventory_items_details_object CHECK (jsonb_typeof(details) = 'object');

ALTER TABLE public.inventory_serials
    ADD COLUMN asset_number text NOT NULL DEFAULT ''
        CONSTRAINT inventory_serials_asset_number CHECK (length(asset_number) <= 60);

ALTER TABLE public.inventory_transfers
    ADD COLUMN kind text NOT NULL DEFAULT ''
        CONSTRAINT inventory_transfers_kind CHECK (length(kind) <= 40),
    ADD COLUMN assigned_to uuid,
    ADD COLUMN route_on date;
"""

_PAYABLES_PARITY = """
CREATE TABLE public.payables_record_details (
    tenant_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT payables_record_details_kind CHECK (kind IN ('vendor', 'po')),
    record_id uuid NOT NULL,
    data jsonb NOT NULL CONSTRAINT payables_record_details_object
        CHECK (jsonb_typeof(data) = 'object'),
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, kind, record_id)
);

CREATE TABLE public.payables_detail_changes (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT payables_detail_changes_kind CHECK (kind = 'po'),
    record_id uuid NOT NULL,
    at timestamptz NOT NULL,
    action text NOT NULL CONSTRAINT payables_detail_changes_action
        CHECK (action IN ('added', 'changed')),
    fields jsonb NOT NULL,
    by_user uuid
);
CREATE INDEX payables_detail_changes_idx
    ON public.payables_detail_changes (tenant_id, kind, record_id, at);
CREATE TRIGGER payables_detail_changes_kept
    BEFORE UPDATE OR DELETE ON public.payables_detail_changes
    FOR EACH ROW EXECUTE FUNCTION public.payables_kept();

ALTER TABLE public.payables_notes DROP CONSTRAINT payables_notes_kind;
ALTER TABLE public.payables_notes ADD CONSTRAINT payables_notes_kind
    CHECK (kind IN ('vendor', 'bill', 'po', 'purchase'));
"""

_PAYABLES_AP = """
ALTER TABLE public.payables_bills ADD COLUMN patient_sealed bytea;
ALTER TABLE public.payables_bill_lines
    ADD COLUMN modifiers text[] NOT NULL DEFAULT '{}'
        CONSTRAINT payables_bill_lines_modifiers CHECK (cardinality(modifiers) <= 4);
ALTER TABLE public.payables_payments ADD COLUMN comments text NOT NULL DEFAULT '';
ALTER TABLE public.payables_history DROP CONSTRAINT payables_history_kind;
ALTER TABLE public.payables_history ADD CONSTRAINT payables_history_kind
    CHECK (record_kind IN ('purchase_order', 'bill', 'purchase', 'vendor'));
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)
    op.get_bind().exec_driver_sql(_INVENTORY_PARITY)
    op.get_bind().exec_driver_sql(_PAYABLES_PARITY)
    op.get_bind().exec_driver_sql(_PAYABLES_AP)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
