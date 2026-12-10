"""Final parity round: patients, orders, coverage, directory, documents, HL7 and referrals.

One migration for the whole round, in eight parts. Every change is additive and every
table is named in schema `public`. Forward-only (ADR-007).

## Contacts: the record around a patient

Contacts: a branch and do-not-contact per channel on a contact, phone fingerprints for
search, alerts, allergy and disease lists, recent contacts per person, branch access, the
contact settings, the history of changed fields and the birthday greetings sent.

- `contacts_people` gains `branch_id` (a branch of `tenants`, no foreign key across
  modules), `do_not_text`, `do_not_email`, `do_not_call`, and `phones_indexed`, false until
  the row's phone fingerprints are written (on its next save, or by the first phone search,
  which indexes the rows not yet done).
- `contacts_phone_prints`: a keyed fingerprint of each 10-digit phone of a contact.
- `contacts_alerts`: VIP, insurance note or note; the words sealed.
- `contacts_clinical`: an allergy or a disease; everything but its kind sealed.
- `contacts_recent`: the contacts a person opened, with when.
- `contacts_branch_access`: the branches whose contacts a person sees in searches; a
  person with none sees every contact.
- `contacts_settings`: birthday greetings (off by default) and the identity lock (on).
- `contacts_changes`: who changed which fields and when; values sealed; insert-only (a
  trigger refuses an update or a delete). A merged record's history stays under its own
  id and is read with the record kept.
- `contacts_greetings`: one birthday greeting per contact per year.

Additive and forward-only (combined into one t_0079 file on merge).

## Coverage: payer access, authorization usage, address checks

Final parity round, coverage stream (combined into one t_0079 file on merge).

- `coverage_payers`: `branch_ids` (jsonb list of branch ids; empty: every branch),
  `route_ids` (jsonb: the payer's own id for claims, authorizations and remittances when
  it differs from `payer_id`), `eligibility_identity` (jsonb: the NPI, name and tax id sent
  as the provider in eligibility requests to this payer, when not the branch's own) and
  `member_id_formats` (jsonb list of member id masks). Business data.
- `coverage_authorization_lines`: `period` ('' whole authorization, month, quarter, year)
  and `units_per_period`.
- `coverage_authorizations.superseded_by`: the renewal whose approval replaced it.
- `coverage_authorization_orders`: more orders on one authorization (link, carry forward).
- `coverage_authorization_usage`: each use of units, by order and date of service. Only
  ever added.
- `coverage_authorization_log`: the channel may also be email or mail, and the action
  `sent`, `received` or `note` (a communication log a person keeps).
- `coverage_eligibility_checks.line_picks`: the payer line a person picked by hand for an
  order line (jsonb list).

Forward-only.

## Order types, default lines, ICD lists, CMN questions and Rx drafts

Final parity round, ordertypes stream (combined into one t_0079 file on merge).

Order type setup, kept by `orders` (the code and name stay in the `order_type` list):

- `orders_types`: one record per order type: description, position, parent type (a
  sub-type), delivery type, the diagnosis rule (any, warn, limit) and the shipping
  package defaults (jsonb list of packages in grams and millimetres, a signature).
- `orders_type_lines`: the lines a new order of a type gets by default, for every branch
  (`branch_id` null) or one branch (a branch package).
- `orders_type_diagnoses`: the diagnosis codes allowed on orders of a type.
- `orders_type_templates`: PDFs that belong to a type, each a document of `documents` (no
  key), printed from an order.
- `orders_type_messages`: per type and event (created, or the status moved to), the
  orders template to send, and whether it goes without a person pressing Send.
- `orders_type_codes`: an outside system's code for a type (partner feed mapping).
- `orders_device_fields`: device setting definitions per type; `orders_device_values`:
  an order's values, sealed (bound to "orders_device_values").
- `orders_auto_moves`: setting-driven status moves: from a status to another when the
  named checks pass, run by the `run-order-auto-moves` job.
- `orders_paper_links`: one paper (a CMN) used by other orders (conjoined); unlinking
  keeps the row. Only one live link per paper and order.
- `orders_question_sets`: a client's own CMN question sets (the built-in ones are in code).
- `orders_rx_drafts`: draft prescriptions per contact (and order); what it says is sealed
  (bound to "orders_rx_drafts").

Reference:

- `reference_icd_codes`: ICD-10-CM codes loaded from CMS's code file. Business reference
  text, no patient data.

Forward-only.

## Order desk: locks, buckets, notes, call timer, audit, warehouse, owner

The order desk: edit locks, order buckets, owner, warehouse, soft delete of drafts,
field-level change history, calls, patient confirmations, note rules, custom fields, the
delivery address chosen from the contact's addresses, and the order desk settings.

- `platform_edit_locks`: who is editing a record (an order or a contact) now. One row per
  record; a lock past `expires_at` is free. Kept by `connect.platform.locks`.
- `orders_orders` gains `owner_id` (the person answerable for the order, beside the
  assignee who works it), `warehouse_id` (the inventory location that fills it) and
  `deleted_at`, `deleted_by`, `delete_reason`: a draft order deleted by a person with
  `orders.delete` is cancelled and hidden from the lists, never removed.
- `orders_buckets`: an organization's saved filters over every order, with counts.
- `orders_field_changes`: one row per field a save changed (before and after, never the
  medical part's words).
- `orders_calls`: time spent on calls per order, one running call per person.
- `orders_confirmations`: each confirmation sent to the contact from a template, with the
  message `messaging` kept (its words stay sealed there).
- `orders_note_rules`: per order type, the note types allowed and the reasons per type.
- `orders_custom_fields`, `orders_custom_values`: fields an organization adds to orders.
- `orders_delivery_choice`: the address an order goes to, picked from the contact's
  addresses, sealed.
- `orders_desk_settings`: whether completion starts the claim, lines are priced and system
  notes are written.

Forward-only.

## Documents and the fax desk: search, move, zip, shifts and rotation

Final parity round, docs stream (combined into one t_0079 file on merge).

Documents (3 December 2026):
- `documents_versions.action` also takes `crop` (a page cut down to an area).
- `documents_settings`: the organization's upload limits (largest file, the file types,
  files per upload), the notice on an order's new document and how long a zip lasts.
- `documents_history`: moves to another record (with the person's note) and emails (to
  whom), only added.
- `documents_bundles`: a zip of many documents a person asked for, until it lapses.
- `documents_page_words`: the search index of the words on each page of a document's
  version in force, as a `tsvector` (the `simple` configuration), with a GIN index. The
  text of the page itself is not kept here.

Work queue:
- `workqueue_shifts`: who takes a queue's work on which days and hours.
- `workqueue_rotations`: whether a queue's automatic assignment runs, in which time zone,
  and who was given the last item (round robin).
- `workqueue_rotation_log`: starting, stopping, each item given and each taken back, and
  shift changes, only added.

Additive only. Forward-only.

## Directory: facility groups, doctor links, hours, ids, reps

Directory: how each doctor and place wants documents sent, Medicaid ids, working hours,
the marketing rep, the last PECOS answer, facility groups and doctor-to-place links.

- `directory_people` gains `contact_preference` (a code of the `doctor_contact_preference`
  list), `medicaid_id` and `medicaid_state`, `working_hours` (a list of
  `{day, opens, closes}`, day 0 Monday), `rep_user_id` (one of the organization's people,
  no foreign key: people live in the control plane), and `pecos_enrolled` with
  `pecos_checked_at` (what CMS's Order and Referring data said when last asked).
- `directory_places` gains the same, without PECOS, and an `email`.
- `directory_place_groups`: a facility group, its name unique per organization (case
  aside). Never deleted, only deactivated.
- `directory_place_group_members`: a place in a group (many to many).
- `directory_person_places`: a doctor works at a place (many to many), at most one main
  place per doctor.

Every column is optional with a default, so every entry made before reads as it did.
Forward-only.

## Integrations: HL7 acknowledgements and results

HL7 version 2 feeds (final parity round, hl7 stream; combined into one t_0079 file on merge).

- `integrations_inbound.ack_code`, `integrations_outbound.ack_code`: the last HL7
  acknowledgement sent for a message in, or received for a message out.
- `integrations_acks`: every HL7 acknowledgement sent or received, with the control id it
  answers; its text sealed. Only added.
- `integrations_results`: results for a contact from an `ORU` message or typed by a
  person; what they say sealed. A correction is a new row that names the one it replaces.
  Never deleted.
- `integrations_links` may now name an appointment or a result.

Forward-only.

## Intake: the referral portal

The referral portal (intake): hospital staff and nurse navigators send referrals online.

In each organization's own database (the database is the boundary; no row-level security):

- `referral_portal_settings`: one row per organization: whether the portal is open (off
  until a person switches it on) and the words shown above the form.
- `referral_portal_locations`: which branches the portal lists, with their services and a
  note. No row: not listed.
- `referral_users`: the people at facilities (directory facilities, by id) who may send
  referrals. Not people of the organization: no `app_user`, no role, no permission.
- `referral_challenges`, `referral_sessions`, `referral_sign_in_events`: signing in with a
  one-time code by email, as on the patient portal. Only hashes of codes and tokens and
  keyed fingerprints of typed emails and caller addresses are kept.
- `referral_submissions`: a registration: the patient's details and the files' names
  sealed, where it stands, and the Intake faxes and cases it became.
- `referral_submission_files`: the files uploaded with it (the bytes are in the file store).

Forward-only.

Revision ID: t_0079
Revises: t_0078
Create Date: 2026-12-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0079"
down_revision: str | None = "t_0078"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
-- ---- Contacts: the record around a patient ----
ALTER TABLE public.contacts_people
    ADD COLUMN branch_id uuid,
    ADD COLUMN do_not_text boolean NOT NULL DEFAULT false,
    ADD COLUMN do_not_email boolean NOT NULL DEFAULT false,
    ADD COLUMN do_not_call boolean NOT NULL DEFAULT false,
    ADD COLUMN phones_indexed boolean NOT NULL DEFAULT false;

CREATE INDEX contacts_people_branch_idx ON public.contacts_people (tenant_id, branch_id)
    WHERE merged_into IS NULL;
CREATE INDEX contacts_people_unindexed_idx ON public.contacts_people (tenant_id)
    WHERE NOT phones_indexed;

CREATE TABLE public.contacts_phone_prints (
    contact_id uuid NOT NULL REFERENCES public.contacts_people (id),
    print bytea NOT NULL,
    tenant_id uuid NOT NULL,
    PRIMARY KEY (contact_id, print)
);
CREATE INDEX contacts_phone_prints_print_idx ON public.contacts_phone_prints (tenant_id, print);

CREATE TABLE public.contacts_alerts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL REFERENCES public.contacts_people (id),
    kind text NOT NULL
        CONSTRAINT contacts_alerts_kind CHECK (kind IN ('vip', 'insurance', 'other')),
    text_sealed bytea NOT NULL,
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    created_by uuid,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);
CREATE INDEX contacts_alerts_contact_idx ON public.contacts_alerts (tenant_id, contact_id);

CREATE TABLE public.contacts_clinical (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL REFERENCES public.contacts_people (id),
    kind text NOT NULL CONSTRAINT contacts_clinical_kind CHECK (kind IN ('allergy', 'disease')),
    details_sealed bytea NOT NULL,
    alert boolean NOT NULL DEFAULT false,
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    created_by uuid,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);
CREATE INDEX contacts_clinical_contact_idx ON public.contacts_clinical (tenant_id, contact_id);

CREATE TABLE public.contacts_recent (
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    contact_id uuid NOT NULL REFERENCES public.contacts_people (id),
    opened_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, user_id, contact_id)
);
CREATE INDEX contacts_recent_user_idx
    ON public.contacts_recent (tenant_id, user_id, opened_at DESC);

CREATE TABLE public.contacts_branch_access (
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    branch_id uuid NOT NULL,
    created_at timestamptz NOT NULL,
    created_by uuid,
    PRIMARY KEY (tenant_id, user_id, branch_id)
);

CREATE TABLE public.contacts_settings (
    tenant_id uuid PRIMARY KEY,
    birthday_greetings boolean NOT NULL DEFAULT false,
    birthday_channel text NOT NULL DEFAULT 'text_then_email'
        CONSTRAINT contacts_settings_birthday_channel
        CHECK (birthday_channel IN ('text', 'email', 'text_then_email')),
    lock_identity boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

CREATE TABLE public.contacts_changes (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL REFERENCES public.contacts_people (id),
    part text NOT NULL CONSTRAINT contacts_changes_part
        CHECK (part IN ('contact', 'consent', 'profile', 'clinical', 'alert')),
    fields text NOT NULL,
    changes_sealed bytea NOT NULL,
    changed_at timestamptz NOT NULL,
    changed_by uuid
);
CREATE INDEX contacts_changes_contact_idx
    ON public.contacts_changes (tenant_id, contact_id, changed_at DESC);

CREATE FUNCTION public.contacts_changes_insert_only() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'contacts_changes rows are never changed or removed';
END;
$$;
CREATE TRIGGER contacts_changes_insert_only
    BEFORE UPDATE OR DELETE ON public.contacts_changes
    FOR EACH ROW EXECUTE FUNCTION public.contacts_changes_insert_only();

CREATE TABLE public.contacts_greetings (
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL REFERENCES public.contacts_people (id),
    year integer NOT NULL,
    channel text NOT NULL,
    message_id uuid,
    sent_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, contact_id, year)
);

-- ---- Coverage: payer access, authorization usage, address checks ----
ALTER TABLE public.coverage_payers
    ADD COLUMN IF NOT EXISTS branch_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS route_ids jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS eligibility_identity jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS member_id_formats jsonb NOT NULL DEFAULT '[]'::jsonb;

ALTER TABLE public.coverage_authorization_lines
    ADD COLUMN IF NOT EXISTS period text NOT NULL DEFAULT ''
        CONSTRAINT coverage_authorization_lines_period
        CHECK (period IN ('', 'month', 'quarter', 'year')),
    ADD COLUMN IF NOT EXISTS units_per_period integer
        CONSTRAINT coverage_authorization_lines_per_period
        CHECK (units_per_period IS NULL OR units_per_period >= 0);

ALTER TABLE public.coverage_authorizations
    ADD COLUMN IF NOT EXISTS superseded_by uuid;

CREATE TABLE IF NOT EXISTS public.coverage_authorization_orders (
    tenant_id uuid NOT NULL,
    authorization_id uuid NOT NULL REFERENCES public.coverage_authorizations (id),
    order_id uuid NOT NULL,
    how text NOT NULL DEFAULT 'linked'
        CONSTRAINT coverage_authorization_orders_how CHECK (how IN ('linked', 'carried')),
    linked_at timestamptz NOT NULL,
    linked_by uuid,
    PRIMARY KEY (tenant_id, authorization_id, order_id)
);
CREATE INDEX IF NOT EXISTS coverage_authorization_orders_order_idx
    ON public.coverage_authorization_orders (tenant_id, order_id);

CREATE TABLE IF NOT EXISTS public.coverage_authorization_usage (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    authorization_id uuid NOT NULL REFERENCES public.coverage_authorizations (id),
    line_id uuid NOT NULL REFERENCES public.coverage_authorization_lines (id),
    hcpcs text NOT NULL,
    units integer NOT NULL CONSTRAINT coverage_authorization_usage_units CHECK (units <> 0),
    order_id uuid,
    service_date date,
    at timestamptz NOT NULL,
    by_user uuid
);
CREATE INDEX IF NOT EXISTS coverage_authorization_usage_auth_idx
    ON public.coverage_authorization_usage (tenant_id, authorization_id, at);
CREATE INDEX IF NOT EXISTS coverage_authorization_usage_order_idx
    ON public.coverage_authorization_usage (tenant_id, order_id);

CREATE OR REPLACE FUNCTION public.coverage_authorization_usage_kept() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'a use of authorization units is never changed or removed';
END;
$$;
DROP TRIGGER IF EXISTS coverage_authorization_usage_kept
    ON public.coverage_authorization_usage;
CREATE TRIGGER coverage_authorization_usage_kept
    BEFORE UPDATE OR DELETE ON public.coverage_authorization_usage
    FOR EACH ROW EXECUTE FUNCTION public.coverage_authorization_usage_kept();

ALTER TABLE public.coverage_authorization_log
    DROP CONSTRAINT IF EXISTS coverage_authorization_log_channel;
ALTER TABLE public.coverage_authorization_log
    ADD CONSTRAINT coverage_authorization_log_channel
    CHECK (channel IN ('portal', 'fax', 'phone', 'email', 'mail'));
ALTER TABLE public.coverage_authorization_log
    DROP CONSTRAINT IF EXISTS coverage_authorization_log_action;
ALTER TABLE public.coverage_authorization_log
    ADD CONSTRAINT coverage_authorization_log_action CHECK (action IN (
        'submitted', 'checked', 'call', 'fax_sent', 'recorded', 'doctor_asked', 'held',
        'sent', 'received', 'note'
    ));

ALTER TABLE public.coverage_eligibility_checks
    ADD COLUMN IF NOT EXISTS line_picks jsonb NOT NULL DEFAULT '[]'::jsonb;

-- ---- Order types, default lines, ICD lists, CMN questions and Rx drafts ----
CREATE TABLE public.orders_types (
    tenant_id uuid NOT NULL,
    code text NOT NULL,
    description text NOT NULL DEFAULT '',
    position integer NOT NULL DEFAULT 0,
    parent_code text NOT NULL DEFAULT '',
    delivery_type text NOT NULL DEFAULT ''
        CONSTRAINT orders_types_delivery
        CHECK (delivery_type IN ('', 'courier', 'shipment', 'pickup', 'other')),
    diagnosis_rule text NOT NULL DEFAULT 'any'
        CONSTRAINT orders_types_diagnosis_rule CHECK (diagnosis_rule IN ('any', 'warn', 'limit')),
    packages jsonb NOT NULL DEFAULT '[]'::jsonb,
    ship_signature text NOT NULL DEFAULT ''
        CONSTRAINT orders_types_signature CHECK (ship_signature IN ('', 'any', 'adult')),
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, code),
    CONSTRAINT orders_types_not_own_parent CHECK (parent_code <> code)
);

CREATE TABLE public.orders_type_lines (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_type text NOT NULL,
    branch_id uuid,
    position integer NOT NULL DEFAULT 0,
    code text NOT NULL,
    quantity integer NOT NULL DEFAULT 1 CONSTRAINT orders_type_lines_quantity CHECK (quantity >= 1),
    price_type text NOT NULL DEFAULT '',
    modifiers jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at timestamptz NOT NULL,
    created_by uuid
);
CREATE INDEX orders_type_lines_type_idx ON public.orders_type_lines (tenant_id, order_type);
CREATE UNIQUE INDEX orders_type_lines_once_idx
    ON public.orders_type_lines (tenant_id, order_type, COALESCE(branch_id::text, ''), code);

CREATE TABLE public.orders_type_diagnoses (
    tenant_id uuid NOT NULL,
    order_type text NOT NULL,
    code text NOT NULL,
    position integer NOT NULL DEFAULT 0,
    PRIMARY KEY (tenant_id, order_type, code)
);

CREATE TABLE public.orders_type_templates (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_type text NOT NULL,
    title text NOT NULL,
    document_kind text NOT NULL DEFAULT 'OFRM',
    document_id uuid NOT NULL,
    position integer NOT NULL DEFAULT 0,
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    created_by uuid
);
CREATE INDEX orders_type_templates_type_idx
    ON public.orders_type_templates (tenant_id, order_type);

CREATE TABLE public.orders_type_messages (
    tenant_id uuid NOT NULL,
    order_type text NOT NULL,
    event text NOT NULL
        CONSTRAINT orders_type_messages_event
        CHECK (event IN ('created', 'open', 'on_hold', 'done', 'cancelled')),
    template_key text NOT NULL,
    auto_send boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, order_type, event)
);

CREATE TABLE public.orders_type_codes (
    tenant_id uuid NOT NULL,
    system text NOT NULL,
    outside_code text NOT NULL,
    order_type text NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, system, outside_code)
);
CREATE INDEX orders_type_codes_type_idx ON public.orders_type_codes (tenant_id, order_type);

CREATE TABLE public.orders_device_fields (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_type text NOT NULL,
    key text NOT NULL,
    label text NOT NULL,
    kind text NOT NULL
        CONSTRAINT orders_device_fields_kind CHECK (kind IN ('text', 'number', 'choice', 'yes_no')),
    unit text NOT NULL DEFAULT '',
    choices jsonb NOT NULL DEFAULT '[]'::jsonb,
    position integer NOT NULL DEFAULT 0,
    active boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT orders_device_fields_once UNIQUE (tenant_id, order_type, key)
);

CREATE TABLE public.orders_device_values (
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    values_sealed bytea NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, order_id)
);

CREATE TABLE public.orders_auto_moves (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_type text NOT NULL DEFAULT '',
    from_status text NOT NULL
        CONSTRAINT orders_auto_moves_from CHECK (from_status IN ('open', 'on_hold')),
    to_status text NOT NULL
        CONSTRAINT orders_auto_moves_to
            CHECK (to_status IN ('open', 'on_hold', 'done', 'cancelled')),
    checks jsonb NOT NULL DEFAULT '[]'::jsonb,
    note text NOT NULL DEFAULT '',
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    created_by uuid,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT orders_auto_moves_moves CHECK (from_status <> to_status)
);
CREATE INDEX orders_auto_moves_tenant_idx ON public.orders_auto_moves (tenant_id) WHERE active;

CREATE TABLE public.orders_paper_links (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    paper_id uuid NOT NULL,
    order_id uuid NOT NULL,
    item_id uuid,
    linked_at timestamptz NOT NULL,
    linked_by uuid,
    unlinked_at timestamptz,
    unlinked_by uuid
);
CREATE UNIQUE INDEX orders_paper_links_live_idx
    ON public.orders_paper_links (tenant_id, paper_id, order_id) WHERE unlinked_at IS NULL;
CREATE INDEX orders_paper_links_order_idx
    ON public.orders_paper_links (tenant_id, order_id) WHERE unlinked_at IS NULL;

CREATE TABLE public.orders_question_sets (
    tenant_id uuid NOT NULL,
    key text NOT NULL,
    title text NOT NULL,
    paper_kind text NOT NULL DEFAULT '',
    questions jsonb NOT NULL,
    active boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    PRIMARY KEY (tenant_id, key)
);

CREATE TABLE public.orders_rx_drafts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    order_id uuid,
    status text NOT NULL
        CONSTRAINT orders_rx_drafts_status CHECK (status IN ('draft', 'prescribed', 'cancelled')),
    prescriber_id uuid,
    prescriber_name text NOT NULL DEFAULT '',
    prescriber_npi text NOT NULL DEFAULT '',
    body_sealed bytea NOT NULL,
    document_id uuid,
    handed_at timestamptz,
    closed_at timestamptz,
    closed_by uuid,
    close_note text NOT NULL DEFAULT '',
    external_ref text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    created_by uuid,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);
CREATE INDEX orders_rx_drafts_contact_idx ON public.orders_rx_drafts (tenant_id, contact_id);
CREATE INDEX orders_rx_drafts_order_idx
    ON public.orders_rx_drafts (tenant_id, order_id) WHERE order_id IS NOT NULL;

CREATE TABLE public.reference_icd_codes (
    tenant_id uuid NOT NULL,
    code text NOT NULL,
    description text NOT NULL,
    billable boolean NOT NULL DEFAULT true,
    source text NOT NULL DEFAULT '',
    loaded_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, code)
);
CREATE INDEX reference_icd_codes_search_idx
    ON public.reference_icd_codes (tenant_id, lower(description) text_pattern_ops);

-- ---- Order desk: locks, buckets, notes, call timer, audit, warehouse, owner ----
CREATE TABLE public.platform_edit_locks (
    tenant_id uuid NOT NULL,
    record_type text NOT NULL,
    record_id uuid NOT NULL,
    held_by uuid NOT NULL,
    acquired_at timestamptz NOT NULL,
    heartbeat_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    taken_from uuid,
    CONSTRAINT platform_edit_locks_pkey PRIMARY KEY (tenant_id, record_type, record_id),
    CONSTRAINT platform_edit_locks_record_type CHECK (record_type IN ('order', 'contact')),
    CONSTRAINT platform_edit_locks_expiry CHECK (expires_at > heartbeat_at)
);
CREATE INDEX platform_edit_locks_holder_idx ON public.platform_edit_locks (tenant_id, held_by);

ALTER TABLE public.orders_orders
    ADD COLUMN owner_id uuid,
    ADD COLUMN warehouse_id uuid,
    ADD COLUMN deleted_at timestamptz,
    ADD COLUMN deleted_by uuid,
    ADD COLUMN delete_reason text NOT NULL DEFAULT '';
ALTER TABLE public.orders_orders
    ADD CONSTRAINT orders_orders_deleted_cancelled
        CHECK (deleted_at IS NULL OR status = 'cancelled'),
    ADD CONSTRAINT orders_orders_deleted_reason
        CHECK (deleted_at IS NULL OR (deleted_by IS NOT NULL AND delete_reason <> ''));
CREATE INDEX orders_orders_owner_idx ON public.orders_orders (tenant_id, owner_id)
    WHERE owner_id IS NOT NULL;
CREATE INDEX orders_orders_warehouse_idx ON public.orders_orders (tenant_id, warehouse_id)
    WHERE warehouse_id IS NOT NULL;
CREATE INDEX orders_orders_open_type_idx ON public.orders_orders (tenant_id, contact_id, order_type)
    WHERE status IN ('open', 'on_hold') AND deleted_at IS NULL;

CREATE TABLE public.orders_buckets (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    name text NOT NULL,
    filters jsonb NOT NULL DEFAULT '{}'::jsonb,
    position integer NOT NULL DEFAULT 0,
    created_by uuid,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT orders_buckets_pkey PRIMARY KEY (id),
    CONSTRAINT orders_buckets_name CHECK (length(name) BETWEEN 1 AND 60)
);
CREATE UNIQUE INDEX orders_buckets_name_idx ON public.orders_buckets (tenant_id, lower(name));

CREATE TABLE public.orders_field_changes (
    id uuid NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    at timestamptz NOT NULL,
    by_user uuid,
    by_module text NOT NULL DEFAULT '',
    field text NOT NULL,
    before text NOT NULL DEFAULT '',
    after text NOT NULL DEFAULT '',
    CONSTRAINT orders_field_changes_pkey PRIMARY KEY (id)
);
CREATE INDEX orders_field_changes_order_idx
    ON public.orders_field_changes (tenant_id, order_id, at, seq);

CREATE TABLE public.orders_calls (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    user_id uuid NOT NULL,
    started_at timestamptz NOT NULL,
    ended_at timestamptz,
    seconds integer,
    direction text NOT NULL DEFAULT 'out',
    note text NOT NULL DEFAULT '',
    CONSTRAINT orders_calls_pkey PRIMARY KEY (id),
    CONSTRAINT orders_calls_direction CHECK (direction IN ('in', 'out')),
    CONSTRAINT orders_calls_ended CHECK (
        (ended_at IS NULL AND seconds IS NULL)
        OR (ended_at IS NOT NULL AND ended_at >= started_at AND seconds >= 0)
    )
);
CREATE INDEX orders_calls_order_idx ON public.orders_calls (tenant_id, order_id, started_at);
CREATE UNIQUE INDEX orders_calls_running_idx ON public.orders_calls (tenant_id, user_id)
    WHERE ended_at IS NULL;

CREATE TABLE public.orders_confirmations (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    kind text NOT NULL,
    channel text NOT NULL,
    message_id uuid,
    status text NOT NULL,
    problem text NOT NULL DEFAULT '',
    sent_by uuid,
    sent_at timestamptz NOT NULL,
    CONSTRAINT orders_confirmations_pkey PRIMARY KEY (id),
    CONSTRAINT orders_confirmations_channel CHECK (channel IN ('text', 'email'))
);
CREATE INDEX orders_confirmations_order_idx
    ON public.orders_confirmations (tenant_id, order_id, sent_at);

CREATE TABLE public.orders_note_rules (
    tenant_id uuid NOT NULL,
    order_type text NOT NULL DEFAULT '',
    note_type text NOT NULL,
    reasons text[] NOT NULL DEFAULT '{}',
    reason_required boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT orders_note_rules_pkey PRIMARY KEY (tenant_id, order_type, note_type)
);

CREATE TABLE public.orders_custom_fields (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    key text NOT NULL,
    label text NOT NULL,
    kind text NOT NULL,
    choices text[] NOT NULL DEFAULT '{}',
    order_type text NOT NULL DEFAULT '',
    required boolean NOT NULL DEFAULT false,
    position integer NOT NULL DEFAULT 0,
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT orders_custom_fields_pkey PRIMARY KEY (id),
    CONSTRAINT orders_custom_fields_kind
        CHECK (kind IN ('text', 'number', 'date', 'yes_no', 'choice'))
);
CREATE UNIQUE INDEX orders_custom_fields_key_idx ON public.orders_custom_fields (tenant_id, key);

CREATE TABLE public.orders_custom_values (
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    field_key text NOT NULL,
    value text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT orders_custom_values_pkey PRIMARY KEY (tenant_id, order_id, field_key)
);

CREATE TABLE public.orders_delivery_choice (
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    label text NOT NULL DEFAULT '',
    address_sealed bytea NOT NULL,
    chosen_by uuid,
    chosen_at timestamptz NOT NULL,
    CONSTRAINT orders_delivery_choice_pkey PRIMARY KEY (tenant_id, order_id)
);

CREATE TABLE public.orders_desk_settings (
    tenant_id uuid NOT NULL,
    start_claim_on_completion boolean NOT NULL DEFAULT true,
    price_new_lines boolean NOT NULL DEFAULT true,
    system_notes boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT orders_desk_settings_pkey PRIMARY KEY (tenant_id)
);

-- A note a module writes itself (orders' system notes, coverage's verification notes)
-- names that module as its source, as the work queue's items already may.
ALTER TABLE public.workqueue_notes DROP CONSTRAINT workqueue_notes_source;
ALTER TABLE public.workqueue_notes ADD CONSTRAINT workqueue_notes_source
    CHECK (source IN ('person', 'intake', 'orders', 'scheduling', 'inventory', 'billing',
                      'resupply', 'compliance', 'crm', 'payables', 'integrations', 'coverage',
                      'portal', 'legacy'));

-- ---- Documents and the fax desk: search, move, zip, shifts and rotation ----
ALTER TABLE public.documents_versions DROP CONSTRAINT documents_versions_action;
ALTER TABLE public.documents_versions ADD CONSTRAINT documents_versions_action
    CHECK (action IN ('received', 'upload', 'rotate', 'delete', 'split', 'split_off', 'merge',
                      'redact', 'undo', 'crop'));

CREATE TABLE public.documents_settings (
    tenant_id uuid PRIMARY KEY,
    max_mb integer NOT NULL CONSTRAINT documents_settings_max_mb CHECK (max_mb BETWEEN 1 AND 25),
    content_types text[] NOT NULL,
    max_files integer NOT NULL
        CONSTRAINT documents_settings_max_files CHECK (max_files BETWEEN 1 AND 20),
    notify_order_documents boolean NOT NULL DEFAULT true,
    bundle_hours integer NOT NULL
        CONSTRAINT documents_settings_bundle_hours CHECK (bundle_hours BETWEEN 1 AND 168),
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

CREATE TABLE public.documents_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    document_id uuid NOT NULL REFERENCES public.documents_files (id),
    action text NOT NULL CONSTRAINT documents_history_action CHECK (action IN ('moved', 'emailed')),
    at timestamptz NOT NULL,
    by uuid,
    note text NOT NULL DEFAULT '',
    from_owner_type text NOT NULL DEFAULT '',
    from_owner_id uuid,
    to_owner_type text NOT NULL DEFAULT '',
    to_owner_id uuid,
    sent_to text NOT NULL DEFAULT ''
);
CREATE INDEX documents_history_document_idx
    ON public.documents_history (tenant_id, document_id, at DESC);

CREATE TABLE public.documents_bundles (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    created_by uuid NOT NULL,
    storage_key text NOT NULL,
    file_count integer NOT NULL,
    size_bytes bigint NOT NULL,
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    CONSTRAINT documents_bundles_expiry CHECK (expires_at > created_at)
);
CREATE INDEX documents_bundles_tenant_idx ON public.documents_bundles (tenant_id, created_by);

CREATE TABLE public.documents_page_words (
    document_id uuid NOT NULL REFERENCES public.documents_files (id),
    page integer NOT NULL CONSTRAINT documents_page_words_page CHECK (page >= 1),
    tenant_id uuid NOT NULL,
    version integer NOT NULL,
    words tsvector NOT NULL,
    indexed_at timestamptz NOT NULL,
    PRIMARY KEY (document_id, page)
);
CREATE INDEX documents_page_words_search_idx
    ON public.documents_page_words USING gin (words);
CREATE INDEX documents_page_words_tenant_idx ON public.documents_page_words (tenant_id);

CREATE TABLE public.workqueue_shifts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    queue text NOT NULL,
    user_id uuid NOT NULL,
    days smallint[] NOT NULL,
    starts time NOT NULL,
    ends time NOT NULL,
    active boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT workqueue_shifts_person UNIQUE (tenant_id, queue, user_id),
    CONSTRAINT workqueue_shifts_days CHECK (days <@ ARRAY[1, 2, 3, 4, 5, 6, 7]::smallint[]),
    CONSTRAINT workqueue_shifts_hours CHECK (starts <> ends)
);

CREATE TABLE public.workqueue_rotations (
    tenant_id uuid NOT NULL,
    queue text NOT NULL,
    running boolean NOT NULL DEFAULT false,
    time_zone text NOT NULL,
    last_user_id uuid,
    started_at timestamptz,
    started_by uuid,
    stopped_at timestamptz,
    stopped_by uuid,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, queue)
);

CREATE TABLE public.workqueue_rotation_log (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    queue text NOT NULL,
    action text NOT NULL CONSTRAINT workqueue_rotation_log_action
        CHECK (action IN ('started', 'stopped', 'assigned', 'released', 'shift_saved')),
    at timestamptz NOT NULL,
    by uuid,
    user_id uuid,
    record_id uuid,
    detail text NOT NULL DEFAULT ''
);
CREATE INDEX workqueue_rotation_log_queue_idx
    ON public.workqueue_rotation_log (tenant_id, queue, at DESC);

-- ---- Directory: facility groups, doctor links, hours, ids, reps ----
ALTER TABLE public.directory_people
    ADD COLUMN contact_preference text NOT NULL DEFAULT '',
    ADD COLUMN medicaid_id text NOT NULL DEFAULT '',
    ADD COLUMN medicaid_state text NOT NULL DEFAULT '',
    ADD COLUMN working_hours jsonb NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN rep_user_id uuid,
    ADD COLUMN pecos_enrolled boolean,
    ADD COLUMN pecos_checked_at timestamptz;

ALTER TABLE public.directory_people
    ADD CONSTRAINT directory_people_working_hours
        CHECK (jsonb_typeof(working_hours) = 'array'),
    ADD CONSTRAINT directory_people_medicaid_id CHECK (length(medicaid_id) <= 30),
    ADD CONSTRAINT directory_people_pecos_checked
        CHECK ((pecos_enrolled IS NULL) = (pecos_checked_at IS NULL));

ALTER TABLE public.directory_places
    ADD COLUMN contact_preference text NOT NULL DEFAULT '',
    ADD COLUMN email text NOT NULL DEFAULT '',
    ADD COLUMN medicaid_id text NOT NULL DEFAULT '',
    ADD COLUMN medicaid_state text NOT NULL DEFAULT '',
    ADD COLUMN working_hours jsonb NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN rep_user_id uuid;

ALTER TABLE public.directory_places
    ADD CONSTRAINT directory_places_working_hours
        CHECK (jsonb_typeof(working_hours) = 'array'),
    ADD CONSTRAINT directory_places_medicaid_id CHECK (length(medicaid_id) <= 30);

CREATE INDEX directory_people_rep_idx ON public.directory_people (tenant_id, rep_user_id)
    WHERE rep_user_id IS NOT NULL;
CREATE INDEX directory_places_rep_idx ON public.directory_places (tenant_id, rep_user_id)
    WHERE rep_user_id IS NOT NULL;

CREATE TABLE public.directory_place_groups (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
    notes text NOT NULL DEFAULT '',
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    created_by uuid,
    updated_at timestamptz NOT NULL,
    updated_by uuid
);
CREATE UNIQUE INDEX directory_place_groups_name_unique
    ON public.directory_place_groups (tenant_id, lower(name));

CREATE TABLE public.directory_place_group_members (
    group_id uuid NOT NULL REFERENCES public.directory_place_groups (id),
    place_id uuid NOT NULL REFERENCES public.directory_places (id),
    tenant_id uuid NOT NULL,
    added_at timestamptz NOT NULL,
    PRIMARY KEY (group_id, place_id)
);
CREATE INDEX directory_place_group_members_place_idx
    ON public.directory_place_group_members (tenant_id, place_id);

CREATE TABLE public.directory_person_places (
    person_id uuid NOT NULL REFERENCES public.directory_people (id),
    place_id uuid NOT NULL REFERENCES public.directory_places (id),
    tenant_id uuid NOT NULL,
    main boolean NOT NULL DEFAULT false,
    note text NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    created_at timestamptz NOT NULL,
    created_by uuid,
    PRIMARY KEY (person_id, place_id)
);
CREATE INDEX directory_person_places_place_idx
    ON public.directory_person_places (tenant_id, place_id);
CREATE UNIQUE INDEX directory_person_places_one_main
    ON public.directory_person_places (person_id) WHERE main;

-- ---- Integrations: HL7 acknowledgements and results ----
ALTER TABLE public.integrations_inbound
    ADD COLUMN ack_code text NOT NULL DEFAULT ''
    CONSTRAINT integrations_inbound_ack_code
    CHECK (ack_code IN ('', 'AA', 'AE', 'AR', 'CA', 'CE', 'CR'));
ALTER TABLE public.integrations_outbound
    ADD COLUMN ack_code text NOT NULL DEFAULT ''
    CONSTRAINT integrations_outbound_ack_code
    CHECK (ack_code IN ('', 'AA', 'AE', 'AR', 'CA', 'CE', 'CR'));

ALTER TABLE public.integrations_links DROP CONSTRAINT integrations_links_kind;
ALTER TABLE public.integrations_links ADD CONSTRAINT integrations_links_kind
    CHECK (kind IN ('contact', 'order', 'document', 'policy', 'appointment', 'result'));

CREATE TABLE public.integrations_acks (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    connection_id uuid NOT NULL REFERENCES public.integrations_connections (id),
    direction text NOT NULL CONSTRAINT integrations_acks_direction
        CHECK (direction IN ('in', 'out')),
    message_id uuid,
    code text NOT NULL DEFAULT '' CONSTRAINT integrations_acks_code
        CHECK (code IN ('', 'AA', 'AE', 'AR', 'CA', 'CE', 'CR')),
    control_id text NOT NULL DEFAULT '',
    text text NOT NULL DEFAULT '',
    raw_sealed bytea NOT NULL,
    at timestamptz NOT NULL
);
CREATE INDEX integrations_acks_message_idx
    ON public.integrations_acks (tenant_id, message_id, at);
CREATE INDEX integrations_acks_connection_idx
    ON public.integrations_acks (tenant_id, connection_id, at DESC);

CREATE TABLE public.integrations_results (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    order_id uuid,
    connection_id uuid REFERENCES public.integrations_connections (id),
    inbound_id uuid REFERENCES public.integrations_inbound (id),
    replaces_id uuid REFERENCES public.integrations_results (id),
    status text NOT NULL CONSTRAINT integrations_results_status
        CHECK (status IN ('preliminary', 'final', 'corrected', 'cancelled')),
    source text NOT NULL CONSTRAINT integrations_results_source
        CHECK (source IN ('feed', 'person')),
    observed_at timestamptz,
    reported_at timestamptz,
    body_sealed bytea NOT NULL,
    created_at timestamptz NOT NULL,
    created_by uuid,
    CONSTRAINT integrations_results_from_feed
        CHECK (source = 'person' OR connection_id IS NOT NULL)
);
CREATE INDEX integrations_results_contact_idx
    ON public.integrations_results (tenant_id, contact_id, created_at DESC);
CREATE INDEX integrations_results_order_idx
    ON public.integrations_results (tenant_id, order_id)
    WHERE order_id IS NOT NULL;

-- ---- Intake: the referral portal ----
CREATE TABLE public.referral_portal_settings (
    tenant_id uuid PRIMARY KEY,
    enabled boolean NOT NULL DEFAULT false,
    welcome text NOT NULL DEFAULT '' CONSTRAINT referral_portal_settings_welcome
        CHECK (length(welcome) <= 1000),
    updated_at timestamptz,
    updated_by uuid
);

CREATE TABLE public.referral_portal_locations (
    tenant_id uuid NOT NULL,
    branch_id uuid NOT NULL,
    listed boolean NOT NULL DEFAULT false,
    services text[] NOT NULL DEFAULT '{}' CONSTRAINT referral_portal_locations_services
        CHECK (cardinality(services) <= 30),
    note text NOT NULL DEFAULT '' CONSTRAINT referral_portal_locations_note
        CHECK (length(note) <= 500),
    updated_at timestamptz,
    updated_by uuid,
    PRIMARY KEY (tenant_id, branch_id)
);

CREATE TABLE public.referral_users (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    place_id uuid NOT NULL,
    first_name text NOT NULL CONSTRAINT referral_users_first_name
        CHECK (length(first_name) BETWEEN 1 AND 60),
    last_name text NOT NULL CONSTRAINT referral_users_last_name
        CHECK (length(last_name) BETWEEN 1 AND 60),
    email text NOT NULL CONSTRAINT referral_users_email
        CHECK (length(email) <= 254 AND email = lower(email)),
    phone text NOT NULL DEFAULT '',
    title text NOT NULL DEFAULT '' CONSTRAINT referral_users_title CHECK (length(title) <= 80),
    status text NOT NULL CONSTRAINT referral_users_status
        CHECK (status IN ('invited', 'active', 'disabled')),
    created_at timestamptz NOT NULL,
    created_by uuid,
    invited_at timestamptz,
    invite_sent boolean NOT NULL DEFAULT false,
    last_sign_in_at timestamptz,
    disabled_at timestamptz,
    disabled_by uuid
);
CREATE UNIQUE INDEX referral_users_email_unique ON public.referral_users (tenant_id, email);
CREATE INDEX referral_users_place_idx ON public.referral_users (tenant_id, place_id);

CREATE TABLE public.referral_challenges (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    address_lookup bytea NOT NULL,
    user_id uuid REFERENCES public.referral_users (id),
    code_hash bytea NOT NULL,
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    sent_at timestamptz NOT NULL,
    send_count integer NOT NULL DEFAULT 1 CONSTRAINT referral_challenges_send_count
        CHECK (send_count >= 1),
    tries integer NOT NULL DEFAULT 0 CONSTRAINT referral_challenges_tries CHECK (tries >= 0),
    used_at timestamptz
);
CREATE INDEX referral_challenges_created_idx
    ON public.referral_challenges (tenant_id, created_at);

CREATE TABLE public.referral_sessions (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES public.referral_users (id),
    token_hash bytea NOT NULL CONSTRAINT referral_sessions_token_hash
        CHECK (length(token_hash) = 32),
    created_at timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    ended_at timestamptz
);
CREATE UNIQUE INDEX referral_sessions_token_unique ON public.referral_sessions (token_hash);
CREATE INDEX referral_sessions_user_idx ON public.referral_sessions (tenant_id, user_id);

CREATE TABLE public.referral_sign_in_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id uuid NOT NULL,
    address_lookup bytea,
    caller_lookup bytea NOT NULL,
    outcome text NOT NULL CONSTRAINT referral_sign_in_events_outcome
        CHECK (outcome IN ('sent', 'no_match', 'wrong_code', 'captcha_failed', 'signed_in')),
    at timestamptz NOT NULL
);
CREATE INDEX referral_sign_in_events_address_idx
    ON public.referral_sign_in_events (tenant_id, address_lookup, at);
CREATE INDEX referral_sign_in_events_caller_idx
    ON public.referral_sign_in_events (tenant_id, caller_lookup, at);

CREATE TABLE public.referral_submissions (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    number text NOT NULL,
    user_id uuid NOT NULL REFERENCES public.referral_users (id),
    place_id uuid NOT NULL,
    branch_id uuid,
    details_sealed bytea NOT NULL,
    service text NOT NULL DEFAULT '' CONSTRAINT referral_submissions_service
        CHECK (length(service) <= 200),
    status text NOT NULL CONSTRAINT referral_submissions_status
        CHECK (status IN ('received', 'handed_over', 'declined')),
    created_at timestamptz NOT NULL,
    handed_over_at timestamptz,
    fax_ids uuid[] NOT NULL DEFAULT '{}',
    case_ids uuid[] NOT NULL DEFAULT '{}',
    problem text NOT NULL DEFAULT '',
    declined_at timestamptz,
    declined_by uuid,
    decline_reason text NOT NULL DEFAULT '' CONSTRAINT referral_submissions_reason
        CHECK (length(decline_reason) <= 500)
);
CREATE UNIQUE INDEX referral_submissions_number_unique
    ON public.referral_submissions (tenant_id, number);
CREATE INDEX referral_submissions_status_idx
    ON public.referral_submissions (tenant_id, status, created_at);
CREATE INDEX referral_submissions_user_idx
    ON public.referral_submissions (tenant_id, user_id, created_at DESC);
CREATE INDEX referral_submissions_place_idx
    ON public.referral_submissions (tenant_id, place_id, created_at DESC);

CREATE TABLE public.referral_submission_files (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    submission_id uuid NOT NULL REFERENCES public.referral_submissions (id),
    position integer NOT NULL CONSTRAINT referral_submission_files_position
        CHECK (position >= 0),
    kind text NOT NULL CONSTRAINT referral_submission_files_kind
        CHECK (kind IN ('order', 'notes', 'face_sheet', 'insurance_card', 'other')),
    content_type text NOT NULL CONSTRAINT referral_submission_files_type
        CHECK (content_type IN ('application/pdf', 'image/png', 'image/jpeg', 'image/tiff')),
    size_bytes integer NOT NULL CONSTRAINT referral_submission_files_size
        CHECK (size_bytes > 0),
    sha256 text NOT NULL,
    storage_key text NOT NULL,
    created_at timestamptz NOT NULL
);
CREATE INDEX referral_submission_files_submission_idx
    ON public.referral_submission_files (submission_id, position);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
