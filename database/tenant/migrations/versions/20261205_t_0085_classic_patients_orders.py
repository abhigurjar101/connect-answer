"""The old UI's patients and orders screens: the fields they still lacked.

Each part below belongs to one screen family; a part left empty adds nothing.

Forward-only.

Revision ID: t_0085
Revises: t_0084
Create Date: 2026-12-05
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0085"
down_revision: str | None = "t_0084"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# --- orders (classic orders screens) ---
# `orders_details`: an order's working details and its items' billing details (the old
# order screens' Billing/Setup date, technician, STAT, instructions, VGM, clinical doctor
# details, DIF guide sheet, product extras), one sealed JSON per order.
# `orders_shipment_packages.declared_cents`: the value declared to the carrier (Print
# Shipping's Monetary Value); 0 leaves the carrier's default liability.
_ORDERS = """
CREATE TABLE public.orders_details (
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    details_sealed bytea NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT orders_details_pkey PRIMARY KEY (tenant_id, order_id)
);

ALTER TABLE public.orders_shipment_packages
    ADD COLUMN declared_cents integer NOT NULL DEFAULT 0
        CONSTRAINT orders_shipment_packages_declared CHECK (declared_cents BETWEEN 0 AND 5000000);
"""

# --- patients and registration ---
# The old patient screens' details are sealed in the patient profile; `legacy_hash` is a
# keyed fingerprint of the patient's id in an earlier system, to find them by it. A
# contact link gains how the linked person is related. A payment and a payment request
# gain the branch they are booked to. A directory place gains whether it offers emergency
# services and the self-pay price quoted there (the registration's location search).
_PATIENTS = """
ALTER TABLE public.contacts_patient_profiles ADD COLUMN legacy_hash bytea;
CREATE INDEX contacts_patient_profiles_legacy
    ON public.contacts_patient_profiles (tenant_id, legacy_hash) WHERE legacy_hash IS NOT NULL;
ALTER TABLE public.contacts_links ADD COLUMN relationship text NOT NULL DEFAULT '';
ALTER TABLE public.billing_payments ADD COLUMN branch_id uuid;
ALTER TABLE public.billing_payment_requests ADD COLUMN branch_id uuid;
ALTER TABLE public.directory_places
    ADD COLUMN emergency_services boolean NOT NULL DEFAULT false,
    ADD COLUMN price_cents integer
        CONSTRAINT directory_places_price CHECK (price_cents BETWEEN 0 AND 100000000);
"""

# --- paperwork, fax and documents ---
_PAPERWORK = ""

# --- buckets ---
# A patient's or an order's own team channel (the patient dashboard's "My Team" tab): the
# record a team chat channel belongs to. The columns come from t_0084; this adds the
# record type check.
_BUCKETS = """
ALTER TABLE public.chat_channels
    ADD CONSTRAINT chat_channels_record_type CHECK (record_type IN ('', 'contact', 'order'));
"""


def upgrade() -> None:
    for part in (_ORDERS, _PATIENTS, _PAPERWORK, _BUCKETS):
        if part.strip():
            op.get_bind().exec_driver_sql(part)


def downgrade() -> None:
    raise NotImplementedError("tenant migrations are forward-only")
