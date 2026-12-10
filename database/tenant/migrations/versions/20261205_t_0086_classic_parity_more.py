"""The old UI's remaining fields, served by the API.

Each section below belongs to one area of the old UI; a section with nothing in it adds nothing.

- Chat and portals: at most one `chat_channels` row per record and audience (a patient's
  team and external conversations, on t_0084's record columns),
  `messaging_conversation_marks` (a person's unread, archived and favourite texting
  conversations) and a name on `documents_bundles` (the Facility Portal's zipped downloads).
- CRM: `details` on opportunities (the old form's plain stored fields) and
  `crm_task_details` (a CRM task's opportunity, start date and description).
- Order types: `setup` on `orders_types` (tags, legacy id, billing switches, declared value,
  bucket, compliance days, AI configs), product default durations and flags on
  `orders_type_lines`, a device field's default value and required flags.
- Tenant setup: `details` and a sealed bank account on branches, phone, fax and email on the
  company profile, `tenant_staff_profiles` (a person's work profile, by email), inventory
  location `details`, the state, days and dates of a service area, and
  `scheduling_holiday_rules` (repeating holidays).
- Directory: `details` on doctors, places and facility groups (prefix, middle name, mobile,
  second rep, location id, CRM tab values, a group's code and contacts).
- Admin billing: `details` on payers (the old Insurance Provider and Billing Payer fields),
  `coverage_eligibility_payer_settings` (an eligibility payer's type and search options, or
  a payer the organization adds), comments on fee schedules and `details` on fee lines,
  `billing_medicare_zip_codes`, posting code setup on `billing_adjustment_codes`, and the
  organization's own fields on the HCPCS and ICD-10 code tables.
- Admin general, other and superadmin: `reference_records`, the rows of the setup record
  lists (fax shifts, report groups, BI and Power BI setup, rule groups and the like), plain
  values checked against each list's fields in `reference`.

Forward-only.

Revision ID: t_0086
Revises: t_0085
Create Date: 2026-12-05
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0086"
down_revision: str | None = "t_0085"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# --- chat and portals ---
_CHAT_PORTALS = """
CREATE UNIQUE INDEX IF NOT EXISTS chat_channels_one_per_record
    ON public.chat_channels (tenant_id, record_type, record_id, audience)
    WHERE record_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS public.messaging_conversation_marks (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    contact_id uuid,
    address_hash bytea,
    unread boolean NOT NULL DEFAULT false,
    archived boolean NOT NULL DEFAULT false,
    favourite boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL,
    CONSTRAINT messaging_conversation_marks_one
        CHECK ((contact_id IS NULL) <> (address_hash IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS messaging_conversation_marks_contact
    ON public.messaging_conversation_marks (tenant_id, user_id, contact_id)
    WHERE contact_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS messaging_conversation_marks_number
    ON public.messaging_conversation_marks (tenant_id, user_id, address_hash)
    WHERE address_hash IS NOT NULL;

ALTER TABLE public.documents_bundles ADD COLUMN IF NOT EXISTS name text NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS documents_bundles_mine
    ON public.documents_bundles (tenant_id, created_by, created_at DESC);
"""

# --- CRM, mail and reports ---
_CRM_REPORTS = """
ALTER TABLE public.crm_opportunities
    ADD COLUMN IF NOT EXISTS details jsonb NOT NULL DEFAULT '{}'::jsonb;

CREATE TABLE IF NOT EXISTS public.crm_task_details (
    task_id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    account_id uuid NOT NULL REFERENCES public.crm_accounts (id),
    opportunity_id uuid REFERENCES public.crm_opportunities (id),
    start_on date,
    description text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL,
    updated_by uuid
);
CREATE INDEX IF NOT EXISTS crm_task_details_opportunity_idx
    ON public.crm_task_details (tenant_id, opportunity_id);
"""

# --- admin: billing ---
_ADMIN_BILLING = """
ALTER TABLE public.coverage_payers
    ADD COLUMN IF NOT EXISTS details jsonb NOT NULL DEFAULT '{}'::jsonb;

CREATE TABLE IF NOT EXISTS public.coverage_eligibility_payer_settings (
    tenant_id uuid NOT NULL,
    payer_id text NOT NULL,
    name text NOT NULL DEFAULT '',
    payer_type text NOT NULL DEFAULT '',
    patient_search text NOT NULL DEFAULT '',
    provider_search text NOT NULL DEFAULT '',
    own boolean NOT NULL DEFAULT false,
    active boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, payer_id)
);

ALTER TABLE public.billing_fee_schedules
    ADD COLUMN IF NOT EXISTS comments text NOT NULL DEFAULT '';
ALTER TABLE public.billing_fee_lines
    ADD COLUMN IF NOT EXISTS details jsonb NOT NULL DEFAULT '{}'::jsonb;

CREATE TABLE IF NOT EXISTS public.billing_medicare_zip_codes (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    schedule_id uuid REFERENCES public.billing_fee_schedules (id),
    state text NOT NULL CONSTRAINT billing_medicare_zip_codes_state CHECK (state ~ '^[A-Z]{2}$'),
    zip text NOT NULL CONSTRAINT billing_medicare_zip_codes_zip
        CHECK (zip ~ '^[0-9]{5}(-[0-9]{4})?$'),
    region text NOT NULL DEFAULT '',
    cba text NOT NULL DEFAULT '',
    cba_name text NOT NULL DEFAULT '',
    rural boolean NOT NULL DEFAULT false,
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    created_by uuid,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);
CREATE INDEX IF NOT EXISTS billing_medicare_zip_codes_zip_idx
    ON public.billing_medicare_zip_codes (tenant_id, left(zip, 5));
CREATE UNIQUE INDEX IF NOT EXISTS billing_medicare_zip_codes_once
    ON public.billing_medicare_zip_codes
        (tenant_id, zip, coalesce(schedule_id, '00000000-0000-0000-0000-000000000000'::uuid))
    WHERE active;

ALTER TABLE public.billing_adjustment_codes
    ADD COLUMN IF NOT EXISTS group_code text NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS payment_type text NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS allowed_cas jsonb NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS default_reason boolean NOT NULL DEFAULT false;

ALTER TABLE public.reference_hcpcs_codes
    ADD COLUMN IF NOT EXISTS penalty boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS category text NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS kind text NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS legacy_code text NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS active boolean NOT NULL DEFAULT true,
    ADD COLUMN IF NOT EXISTS by_hand boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS created_at timestamptz,
    ADD COLUMN IF NOT EXISTS created_by uuid;

ALTER TABLE public.reference_icd_codes
    ADD COLUMN IF NOT EXISTS category text NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS user_description text NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS starts_on date,
    ADD COLUMN IF NOT EXISTS ends_on date,
    ADD COLUMN IF NOT EXISTS active boolean NOT NULL DEFAULT true,
    ADD COLUMN IF NOT EXISTS by_hand boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS created_at timestamptz,
    ADD COLUMN IF NOT EXISTS created_by uuid;
"""

# --- admin: tenant setup ---
_ADMIN_TENANT = """
-- admin tenant: tenants and identity (branches, company, staff profiles, teams)
ALTER TABLE public.tenant_branches
    ADD COLUMN IF NOT EXISTS details jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS bank_account_sealed bytea;
ALTER TABLE public.tenant_profiles
    ADD COLUMN IF NOT EXISTS phone text NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS fax text NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS email text NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS public.tenant_staff_profiles (
    tenant_id uuid NOT NULL,
    email text NOT NULL CONSTRAINT tenant_staff_profiles_email CHECK (email = lower(email)),
    details jsonb NOT NULL DEFAULT '{}'::jsonb
        CONSTRAINT tenant_staff_profiles_details CHECK (jsonb_typeof(details) = 'object'),
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, email)
);

-- admin tenant: directory (doctors, facilities, groups)
ALTER TABLE public.directory_people
    ADD COLUMN IF NOT EXISTS details jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE public.directory_places
    ADD COLUMN IF NOT EXISTS details jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE public.directory_place_groups
    ADD COLUMN IF NOT EXISTS details jsonb NOT NULL DEFAULT '{}'::jsonb;

-- admin tenant: orders (order types)
ALTER TABLE public.orders_types ADD COLUMN IF NOT EXISTS setup jsonb;
ALTER TABLE public.orders_type_lines
    ADD COLUMN IF NOT EXISTS setup_minutes integer,
    ADD COLUMN IF NOT EXISTS pickup_minutes integer,
    ADD COLUMN IF NOT EXISTS exchange_minutes integer,
    ADD COLUMN IF NOT EXISTS vendor_product_id text NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS main boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS paper_default boolean NOT NULL DEFAULT false;
ALTER TABLE public.orders_device_fields
    ADD COLUMN IF NOT EXISTS default_value text NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS required_on_save boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS required_on_sign boolean NOT NULL DEFAULT false;

-- admin tenant: inventory and scheduling (warehouses, holidays)
ALTER TABLE public.inventory_locations
    ADD COLUMN IF NOT EXISTS details jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE public.inventory_service_areas
    ADD COLUMN IF NOT EXISTS region text NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS weekdays smallint[] NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS starts_on date,
    ADD COLUMN IF NOT EXISTS ends_on date;
CREATE TABLE IF NOT EXISTS public.scheduling_holiday_rules (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    title text NOT NULL CONSTRAINT scheduling_holiday_rules_title
        CHECK (length(title) BETWEEN 1 AND 120),
    kind text NOT NULL
        CONSTRAINT scheduling_holiday_rules_kind CHECK (kind IN ('fixed', 'floating')),
    month smallint NOT NULL
        CONSTRAINT scheduling_holiday_rules_month CHECK (month BETWEEN 1 AND 12),
    day smallint CONSTRAINT scheduling_holiday_rules_day CHECK (day BETWEEN 1 AND 31),
    weekday smallint CONSTRAINT scheduling_holiday_rules_weekday CHECK (weekday BETWEEN 0 AND 6),
    occurrence smallint
        CONSTRAINT scheduling_holiday_rules_occurrence CHECK (occurrence BETWEEN 1 AND 5),
    observed text NOT NULL DEFAULT 'actual',
    description text NOT NULL DEFAULT '',
    branch_id uuid,
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    created_by uuid
);
CREATE INDEX IF NOT EXISTS scheduling_holiday_rules_tenant_idx
    ON public.scheduling_holiday_rules (tenant_id);

"""

# --- admin: general, other and superadmin ---
_ADMIN_OTHER = """
CREATE TABLE IF NOT EXISTS public.reference_records (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    owner text NOT NULL CONSTRAINT reference_records_owner CHECK (length(owner) BETWEEN 1 AND 40),
    key text NOT NULL CONSTRAINT reference_records_key CHECK (length(key) BETWEEN 1 AND 60),
    active boolean NOT NULL DEFAULT true,
    data jsonb NOT NULL DEFAULT '{}'::jsonb
        CONSTRAINT reference_records_data CHECK (jsonb_typeof(data) = 'object'),
    created_at timestamptz NOT NULL,
    created_by uuid,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);
CREATE INDEX IF NOT EXISTS reference_records_list_idx
    ON public.reference_records (tenant_id, owner, key, created_at);
"""


def upgrade() -> None:
    for block in (_CHAT_PORTALS, _CRM_REPORTS, _ADMIN_BILLING, _ADMIN_TENANT, _ADMIN_OTHER):
        if block.strip():
            op.get_bind().exec_driver_sql(block)


def downgrade() -> None:
    raise NotImplementedError("tenant migrations are forward-only")
