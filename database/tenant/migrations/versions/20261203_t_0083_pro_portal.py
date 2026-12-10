"""The portal for doctors, facilities and labs, and the parity build's other tenant tables.

The professionals' portal (`modules/portal`, decision in its README):

- `pro_members`: an outside professional who may sign in: a doctor of the directory, or a
  named person at a facility or lab of the directory. Phone and email sealed, with keyed
  fingerprints; a doctor's signing PIN as a slow hash only.
- `pro_challenges` and `pro_sessions`: one-time codes and sessions, like the patient
  portal's; the rate limits are the patient portal's own events table.
- `pro_sign_requests`: a paper of an order put on a doctor's portal to sign, and what came
  of it (signed, with the signed copy's document; declined with a reason; withdrawn).
- `pro_shares`: an order shared with a facility or lab, until withdrawn.
- `pro_profile_requests`: a doctor's asked-for change of their details (sealed), decided
  by a person.
- `pro_settings`: which document kinds doctors and facilities see, and the kind a result
  sent back is filed as (empty: off).
- `pro_activity`: what each professional did (signed in, opened, signed, downloaded...).
- `messaging_messages.audience` gains 'professional' for the code and invitation sent to
  a professional, who is not a contact.

The patient and pay portal leftovers: the pay settings (the least a patient may choose to
pay, and an online fee, off), the fee kept on payment requests and payments, and
messaging's document links on the shared secure-link service.

Team chat (`modules/chat`): channels and direct conversations, their members (staff, or an
outside member with a link), messages with tags, the one email notice per message and
person, the settings, and the notifications behind the bell. Then its files (kept by
`documents`), a group's picture, who is online now, and the website chat widget (off by
default; the sites it may be shown on; a visitor's text-code check, with only keyed hashes
of the phone number and the code).

Mail (`modules/messaging`): the organization's Microsoft 365 mailboxes in the app and who
may use each, and what was done in them (never a subject, an address or a body); the mail
itself stays in Microsoft 365. `messaging_messages.audience` gains 'visitor' for a website
chat visitor's code.

Video visits (`modules/portal`): a visit's room, the patient's secure link, and when it
ended.

Forward-only.

Revision ID: t_0083
Revises: t_0082
Create Date: 2026-12-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0083"
down_revision: str | None = "t_0082"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PROS = """
CREATE TABLE public.pro_members (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT pro_members_kind CHECK (kind IN ('doctor', 'facility')),
    directory_id uuid NOT NULL,
    name text NOT NULL CONSTRAINT pro_members_name CHECK (length(name) BETWEEN 2 AND 120),
    email_sealed bytea,
    email_lookup bytea,
    mobile_sealed bytea,
    mobile_lookup bytea,
    npi text NOT NULL DEFAULT '',
    enabled boolean NOT NULL DEFAULT true,
    pin_hash text NOT NULL DEFAULT '',
    pin_set_at timestamptz,
    pin_failures integer NOT NULL DEFAULT 0 CONSTRAINT pro_members_pin_failures
        CHECK (pin_failures >= 0),
    pin_locked_until timestamptz,
    last_sign_in_at timestamptz,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    updated_by uuid,
    CONSTRAINT pro_members_reach CHECK (email_lookup IS NOT NULL OR mobile_lookup IS NOT NULL),
    CONSTRAINT pro_members_email_pair CHECK ((email_sealed IS NULL) = (email_lookup IS NULL)),
    CONSTRAINT pro_members_mobile_pair CHECK ((mobile_sealed IS NULL) = (mobile_lookup IS NULL))
);
CREATE UNIQUE INDEX pro_members_email_unique ON public.pro_members (tenant_id, email_lookup)
    WHERE email_lookup IS NOT NULL;
CREATE UNIQUE INDEX pro_members_mobile_unique ON public.pro_members (tenant_id, mobile_lookup)
    WHERE mobile_lookup IS NOT NULL;
CREATE INDEX pro_members_directory_idx ON public.pro_members (tenant_id, kind, directory_id);

CREATE TABLE public.pro_challenges (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    purpose text NOT NULL CONSTRAINT pro_challenges_purpose
        CHECK (purpose IN ('sign_in', 'pin_reset')),
    address_kind text NOT NULL CONSTRAINT pro_challenges_address_kind
        CHECK (address_kind IN ('text', 'email')),
    address_lookup bytea NOT NULL,
    code_hash bytea NOT NULL,
    member_id uuid REFERENCES public.pro_members (id),
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    sent_at timestamptz NOT NULL,
    send_count integer NOT NULL DEFAULT 1,
    tries integer NOT NULL DEFAULT 0,
    used_at timestamptz,
    link_id uuid REFERENCES public.secure_links (id)
);
CREATE INDEX pro_challenges_created_idx ON public.pro_challenges (tenant_id, created_at);

CREATE TABLE public.pro_sessions (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    member_id uuid NOT NULL REFERENCES public.pro_members (id),
    token_hash bytea NOT NULL CONSTRAINT pro_sessions_token_hash CHECK (length(token_hash) = 32),
    directory_key text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    ended_at timestamptz
);
CREATE UNIQUE INDEX pro_sessions_token_unique ON public.pro_sessions (token_hash);
CREATE INDEX pro_sessions_member_idx ON public.pro_sessions (tenant_id, member_id, created_at);

CREATE TABLE public.pro_sign_requests (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    doctor_id uuid NOT NULL,
    order_id uuid NOT NULL,
    paper_id uuid NOT NULL,
    document_id uuid NOT NULL,
    status text NOT NULL CONSTRAINT pro_sign_requests_status
        CHECK (status IN ('waiting', 'signed', 'declined', 'withdrawn')),
    sent_at timestamptz NOT NULL,
    sent_by uuid,
    note text NOT NULL DEFAULT '' CONSTRAINT pro_sign_requests_note CHECK (length(note) <= 500),
    decided_at timestamptz,
    signed_by_member uuid REFERENCES public.pro_members (id),
    signed_document_id uuid,
    reason text NOT NULL DEFAULT '' CONSTRAINT pro_sign_requests_reason
        CHECK (length(reason) <= 500),
    work_item_id uuid,
    CONSTRAINT pro_sign_requests_signed CHECK (
        status <> 'signed' OR (signed_document_id IS NOT NULL AND decided_at IS NOT NULL)
    )
);
CREATE UNIQUE INDEX pro_sign_requests_one_waiting ON public.pro_sign_requests (tenant_id, paper_id)
    WHERE status = 'waiting';
CREATE INDEX pro_sign_requests_doctor_idx
    ON public.pro_sign_requests (tenant_id, doctor_id, status, sent_at DESC);
CREATE INDEX pro_sign_requests_order_idx ON public.pro_sign_requests (tenant_id, order_id);

CREATE TABLE public.pro_shares (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    place_id uuid NOT NULL,
    order_id uuid NOT NULL,
    shared_at timestamptz NOT NULL,
    shared_by uuid,
    note text NOT NULL DEFAULT '' CONSTRAINT pro_shares_note CHECK (length(note) <= 500),
    withdrawn_at timestamptz,
    withdrawn_by uuid
);
CREATE UNIQUE INDEX pro_shares_one_live ON public.pro_shares (tenant_id, place_id, order_id)
    WHERE withdrawn_at IS NULL;
CREATE INDEX pro_shares_order_idx ON public.pro_shares (tenant_id, order_id);

CREATE TABLE public.pro_profile_requests (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    member_id uuid NOT NULL REFERENCES public.pro_members (id),
    doctor_id uuid NOT NULL,
    values_sealed bytea NOT NULL,
    status text NOT NULL CONSTRAINT pro_profile_requests_status
        CHECK (status IN ('pending', 'approved', 'declined', 'withdrawn')),
    created_at timestamptz NOT NULL,
    decided_at timestamptz,
    decided_by uuid,
    reason text NOT NULL DEFAULT '' CONSTRAINT pro_profile_requests_reason
        CHECK (length(reason) <= 500),
    work_item_id uuid
);
CREATE INDEX pro_profile_requests_status_idx
    ON public.pro_profile_requests (tenant_id, status, created_at);

CREATE TABLE public.pro_settings (
    tenant_id uuid PRIMARY KEY,
    doctor_document_kinds text[] NOT NULL DEFAULT '{}',
    facility_document_kinds text[] NOT NULL DEFAULT '{}',
    result_kind text NOT NULL DEFAULT '',
    updated_at timestamptz,
    updated_by uuid
);

CREATE TABLE public.pro_activity (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id uuid NOT NULL,
    member_id uuid NOT NULL REFERENCES public.pro_members (id),
    action text NOT NULL,
    record_type text NOT NULL DEFAULT '',
    record_id uuid,
    at timestamptz NOT NULL
);
CREATE INDEX pro_activity_member_idx ON public.pro_activity (tenant_id, member_id, at DESC);

ALTER TABLE public.messaging_messages DROP CONSTRAINT messaging_messages_audience;
ALTER TABLE public.messaging_messages ADD CONSTRAINT messaging_messages_audience
    CHECK (audience IN ('doctor', 'patient', 'payer', 'contact', 'professional'));
"""

_PAY = """
ALTER TABLE public.portal_settings
    ADD COLUMN pay_minimum_cents integer NOT NULL DEFAULT 100
        CONSTRAINT portal_settings_pay_minimum CHECK (pay_minimum_cents BETWEEN 100 AND 100000),
    ADD COLUMN pay_fee_cents integer NOT NULL DEFAULT 0
        CONSTRAINT portal_settings_pay_fee CHECK (pay_fee_cents BETWEEN 0 AND 2500),
    ADD COLUMN pay_fee_basis_points integer NOT NULL DEFAULT 0
        CONSTRAINT portal_settings_pay_fee_share CHECK (pay_fee_basis_points BETWEEN 0 AND 500);

ALTER TABLE public.billing_payment_requests
    ADD COLUMN fee_cents bigint NOT NULL DEFAULT 0
        CONSTRAINT billing_payment_requests_fee CHECK (fee_cents >= 0);
ALTER TABLE public.billing_payments
    ADD COLUMN fee_cents bigint NOT NULL DEFAULT 0
        CONSTRAINT billing_payments_fee CHECK (fee_cents >= 0);

ALTER TABLE public.messaging_document_links
    ADD COLUMN shared_link_id uuid REFERENCES public.secure_links (id);
"""

_CHAT = """
CREATE TABLE public.chat_settings (
    tenant_id uuid PRIMARY KEY,
    notice_minutes integer NOT NULL DEFAULT 15 CONSTRAINT chat_settings_notice_minutes
        CHECK (notice_minutes BETWEEN 0 AND 1440),
    updated_at timestamptz,
    updated_by uuid
);

CREATE TABLE public.chat_channels (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT chat_channels_kind CHECK (kind IN ('channel', 'direct')),
    name text NOT NULL DEFAULT '' CONSTRAINT chat_channels_name CHECK (length(name) <= 60),
    topic text NOT NULL DEFAULT '' CONSTRAINT chat_channels_topic CHECK (length(topic) <= 250),
    private boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL,
    created_by uuid NOT NULL,
    archived_at timestamptz,
    CONSTRAINT chat_channels_named CHECK (kind = 'direct' OR length(name) >= 2)
);
CREATE UNIQUE INDEX chat_channels_name_unique ON public.chat_channels (tenant_id, lower(name))
    WHERE kind = 'channel';

CREATE TABLE public.chat_guests (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL CONSTRAINT chat_guests_name CHECK (length(name) BETWEEN 2 AND 120),
    email text NOT NULL CONSTRAINT chat_guests_email CHECK (length(email) BETWEEN 5 AND 320),
    created_at timestamptz NOT NULL,
    created_by uuid NOT NULL
);
CREATE UNIQUE INDEX chat_guests_email_unique ON public.chat_guests (tenant_id, email);

CREATE TABLE public.chat_members (
    channel_id uuid NOT NULL REFERENCES public.chat_channels (id),
    who uuid NOT NULL,
    tenant_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT chat_members_kind CHECK (kind IN ('staff', 'guest')),
    role text NOT NULL CONSTRAINT chat_members_role CHECK (role IN ('admin', 'member')),
    joined_at timestamptz NOT NULL,
    last_read_at timestamptz,
    favourite boolean NOT NULL DEFAULT false,
    email_notice boolean NOT NULL DEFAULT true,
    link_id uuid REFERENCES public.secure_links (id),
    PRIMARY KEY (channel_id, who),
    CONSTRAINT chat_members_guest_role CHECK (kind = 'staff' OR role = 'member')
);
CREATE INDEX chat_members_who_idx ON public.chat_members (tenant_id, who);

CREATE TABLE public.chat_posts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    channel_id uuid NOT NULL REFERENCES public.chat_channels (id),
    author uuid NOT NULL,
    author_kind text NOT NULL CONSTRAINT chat_posts_author_kind
        CHECK (author_kind IN ('staff', 'guest')),
    body text NOT NULL CONSTRAINT chat_posts_body CHECK (length(body) <= 4000),
    mentions uuid[] NOT NULL DEFAULT '{}',
    everyone boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL,
    edited_at timestamptz,
    deleted_at timestamptz
);
CREATE INDEX chat_posts_channel_idx ON public.chat_posts (channel_id, created_at DESC);
CREATE INDEX chat_posts_recent_idx ON public.chat_posts (tenant_id, created_at);

CREATE TABLE public.chat_notices (
    post_id uuid NOT NULL REFERENCES public.chat_posts (id),
    who uuid NOT NULL,
    tenant_id uuid NOT NULL,
    sent_at timestamptz NOT NULL,
    PRIMARY KEY (post_id, who)
);

CREATE TABLE public.chat_notifications (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT chat_notifications_kind CHECK (kind ~ '^[a-z][a-z_]{1,39}$'),
    title text NOT NULL CONSTRAINT chat_notifications_title CHECK (length(title) <= 200),
    link text NOT NULL CONSTRAINT chat_notifications_link CHECK (link ~ '^/app/'),
    created_at timestamptz NOT NULL,
    read_at timestamptz
);
CREATE INDEX chat_notifications_user_idx
    ON public.chat_notifications (tenant_id, user_id, created_at DESC);
"""

_MAILBOX = """
CREATE TABLE public.messaging_mailboxes (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    address text NOT NULL CONSTRAINT messaging_mailboxes_address
        CHECK (length(address) BETWEEN 3 AND 320 AND address = lower(address)),
    display_name text NOT NULL CONSTRAINT messaging_mailboxes_display_name
        CHECK (length(display_name) <= 120),
    kind text NOT NULL CONSTRAINT messaging_mailboxes_kind CHECK (kind IN ('shared', 'personal')),
    owner_user_id uuid,
    member_ids uuid[] NOT NULL DEFAULT '{}',
    enabled boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    created_by uuid NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT messaging_mailboxes_owner CHECK (kind = 'shared' OR owner_user_id IS NOT NULL)
);
CREATE UNIQUE INDEX messaging_mailboxes_address_unique
    ON public.messaging_mailboxes (tenant_id, address);

CREATE TABLE public.messaging_mailbox_actions (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    mailbox_id uuid NOT NULL REFERENCES public.messaging_mailboxes (id),
    user_id uuid NOT NULL,
    action text NOT NULL CONSTRAINT messaging_mailbox_actions_action CHECK (action IN
        ('send', 'reply', 'reply_all', 'forward', 'move', 'delete', 'read', 'unread')),
    at timestamptz NOT NULL
);
CREATE INDEX messaging_mailbox_actions_mailbox_idx
    ON public.messaging_mailbox_actions (mailbox_id, at DESC);

ALTER TABLE public.messaging_messages DROP CONSTRAINT messaging_messages_audience;
ALTER TABLE public.messaging_messages ADD CONSTRAINT messaging_messages_audience
    CHECK (audience IN ('doctor', 'patient', 'payer', 'contact', 'professional', 'visitor'));
"""

_CHAT_MORE = """
CREATE TABLE public.chat_files (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    channel_id uuid NOT NULL REFERENCES public.chat_channels (id),
    post_id uuid NOT NULL REFERENCES public.chat_posts (id),
    document_id uuid NOT NULL,
    name text NOT NULL CONSTRAINT chat_files_name CHECK (length(name) BETWEEN 1 AND 200),
    content_type text NOT NULL,
    size_bytes integer NOT NULL CONSTRAINT chat_files_size CHECK (size_bytes > 0),
    created_at timestamptz NOT NULL
);
CREATE INDEX chat_files_post_idx ON public.chat_files (post_id);

CREATE TABLE public.chat_pictures (
    channel_id uuid PRIMARY KEY REFERENCES public.chat_channels (id),
    tenant_id uuid NOT NULL,
    document_id uuid NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid NOT NULL
);

CREATE TABLE public.chat_presence (
    tenant_id uuid NOT NULL,
    who uuid NOT NULL,
    seen_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, who)
);

ALTER TABLE public.chat_guests ADD COLUMN source text NOT NULL DEFAULT 'invited'
    CONSTRAINT chat_guests_source CHECK (source IN ('invited', 'website'));

CREATE TABLE public.chat_website (
    tenant_id uuid PRIMARY KEY,
    enabled boolean NOT NULL DEFAULT false,
    origins text[] NOT NULL DEFAULT '{}',
    answerer_ids uuid[] NOT NULL DEFAULT '{}',
    greeting text NOT NULL DEFAULT '' CONSTRAINT chat_website_greeting
        CHECK (length(greeting) <= 300),
    text_check boolean NOT NULL DEFAULT true,
    updated_at timestamptz,
    updated_by uuid
);

CREATE TABLE public.chat_website_checks (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL CONSTRAINT chat_website_checks_name CHECK (length(name) BETWEEN 2 AND 120),
    email text NOT NULL CONSTRAINT chat_website_checks_email
        CHECK (length(email) BETWEEN 5 AND 320),
    phone_hash bytea NOT NULL CONSTRAINT chat_website_checks_phone CHECK (length(phone_hash) = 32),
    code_hash bytea NOT NULL CONSTRAINT chat_website_checks_code CHECK (length(code_hash) = 32),
    origin text NOT NULL,
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    attempts integer NOT NULL DEFAULT 0 CONSTRAINT chat_website_checks_attempts
        CHECK (attempts BETWEEN 0 AND 10),
    verified_at timestamptz,
    channel_id uuid REFERENCES public.chat_channels (id)
);
CREATE INDEX chat_website_checks_phone_idx
    ON public.chat_website_checks (tenant_id, phone_hash, created_at DESC);
"""

_VIDEO = """
CREATE TABLE public.portal_video_visits (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    appointment_id uuid,
    room_name text NOT NULL CONSTRAINT portal_video_visits_room_name
        CHECK (room_name ~ '^[a-z0-9-]{8,64}$'),
    room_id text NOT NULL DEFAULT '',
    link_id uuid REFERENCES public.secure_links (id),
    status text NOT NULL CONSTRAINT portal_video_visits_status CHECK (status IN ('open', 'ended')),
    created_at timestamptz NOT NULL,
    created_by uuid NOT NULL,
    joined_at timestamptz,
    ended_at timestamptz,
    ended_by uuid
);
CREATE INDEX portal_video_visits_contact_idx
    ON public.portal_video_visits (tenant_id, contact_id, created_at DESC);
CREATE INDEX portal_video_visits_appointment_idx
    ON public.portal_video_visits (tenant_id, appointment_id) WHERE appointment_id IS NOT NULL;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_PROS)
    op.get_bind().exec_driver_sql(_PAY)
    op.get_bind().exec_driver_sql(_CHAT)
    op.get_bind().exec_driver_sql(_MAILBOX)
    op.get_bind().exec_driver_sql(_CHAT_MORE)
    op.get_bind().exec_driver_sql(_VIDEO)


def downgrade() -> None:
    raise NotImplementedError("tenant migrations are forward-only")
