"""Final parity round: organization settings, sign-in, templates, audit, CRM, reporting, work queue, AI and loader.

Each section below is written by one area of the final parity round. Every change is
additive. Forward-only.

Revision ID: t_0082
Revises: t_0081
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa  # noqa: F401
from alembic import op  # noqa: F401

revision: str = "t_0082"
down_revision: str | None = "t_0081"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    _org_settings()
    _sso_and_api_accounts()
    _templates_and_mailboxes()
    _audit()
    _crm()
    _reporting()
    _workqueue()
    _workflows()
    _ai()
    _ai_agents()
    _loader()


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")


# --- org_settings: owned by the org_settings area; edit only this function ---
_ORG = """
CREATE TABLE public.organization_branding (
    tenant_id uuid PRIMARY KEY,
    display_name text NOT NULL DEFAULT '' CHECK (length(display_name) <= 120),
    accent_color text NOT NULL DEFAULT '' CHECK (accent_color = '' OR accent_color ~ '^#[0-9a-f]{6}$'),
    support_email text NOT NULL DEFAULT '' CHECK (length(support_email) <= 254),
    support_phone text NOT NULL DEFAULT '' CHECK (length(support_phone) <= 25),
    portal_welcome text NOT NULL DEFAULT '' CHECK (length(portal_welcome) <= 300),
    updated_at timestamptz NOT NULL,
    updated_by uuid NOT NULL
);

CREATE TABLE public.organization_short_links (
    tenant_id uuid NOT NULL,
    code text NOT NULL CHECK (code ~ '^[a-z0-9]{7}$'),
    target text NOT NULL CHECK (target ~ '^/(p|app)(/|$)' AND length(target) <= 500),
    label text NOT NULL DEFAULT '' CHECK (length(label) <= 120),
    created_by uuid NOT NULL,
    created_at timestamptz NOT NULL,
    expires_at timestamptz,
    disabled boolean NOT NULL DEFAULT false,
    uses integer NOT NULL DEFAULT 0 CHECK (uses >= 0),
    PRIMARY KEY (tenant_id, code)
);
"""


def _org_settings() -> None:
    op.get_bind().exec_driver_sql(_ORG)


# --- sso_and_api_accounts: owned by the sso_and_api_accounts area; edit only this function ---
_SIGN_IN = """
ALTER TABLE public.identity_sign_in_settings ADD COLUMN password_max_days smallint
    CONSTRAINT identity_sign_in_settings_password_days
    CHECK (password_max_days IS NULL OR password_max_days IN (30, 60, 90, 180, 365));
ALTER TABLE public.user_credential ADD COLUMN password_changed_at timestamptz;

CREATE TABLE public.identity_api_accounts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    name text NOT NULL CHECK (length(name) BETWEEN 2 AND 80),
    client_id text NOT NULL UNIQUE CHECK (client_id ~ '^ca_[0-9a-f]{32}_[0-9a-f]{12}$'),
    scopes text[] NOT NULL CHECK (cardinality(scopes) >= 1),
    created_by uuid NOT NULL,
    created_at timestamptz NOT NULL,
    secret_hash text NOT NULL CHECK (length(secret_hash) = 64),
    previous_hash text CHECK (previous_hash IS NULL OR length(previous_hash) = 64),
    previous_until timestamptz,
    rotated_at timestamptz,
    last_used_at timestamptz,
    revoked_at timestamptz
);

CREATE TABLE public.identity_api_tokens (
    token_hash text PRIMARY KEY CHECK (length(token_hash) = 64),
    tenant_id uuid NOT NULL,
    account_id uuid NOT NULL REFERENCES public.identity_api_accounts (id),
    scopes text[] NOT NULL,
    issued_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX identity_api_tokens_account ON public.identity_api_tokens (tenant_id, account_id);
"""

# SAML single sign-on, one-time sign-in codes by text or email, and the digital PIN.
_SSO_CODES_PIN = """
CREATE TABLE public.identity_saml_settings (
    tenant_id uuid PRIMARY KEY,
    enabled boolean NOT NULL DEFAULT false,
    idp_entity_id text NOT NULL DEFAULT '' CHECK (length(idp_entity_id) <= 300),
    idp_sso_url text NOT NULL DEFAULT '' CHECK (length(idp_sso_url) <= 1000),
    idp_certificate text NOT NULL DEFAULT '' CHECK (length(idp_certificate) <= 10000),
    require_saml boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL,
    updated_by uuid,
    CONSTRAINT identity_saml_settings_require CHECK (enabled OR NOT require_saml)
);

CREATE TABLE public.identity_saml_assertions_seen (
    assertion_id text PRIMARY KEY CHECK (length(assertion_id) BETWEEN 1 AND 256),
    seen_at timestamptz NOT NULL,
    keep_until timestamptz NOT NULL
);
CREATE INDEX identity_saml_assertions_seen_until
    ON public.identity_saml_assertions_seen (keep_until);

CREATE TABLE public.identity_sign_in_options (
    tenant_id uuid PRIMARY KEY,
    sms_codes boolean NOT NULL DEFAULT false,
    email_codes boolean NOT NULL DEFAULT false,
    digital_pin boolean NOT NULL DEFAULT false,
    pin_lockout smallint NOT NULL DEFAULT 5 CHECK (pin_lockout BETWEEN 3 AND 10),
    updated_at timestamptz NOT NULL,
    updated_by uuid
);

CREATE TABLE public.user_code_method (
    user_id uuid PRIMARY KEY REFERENCES public.app_user (id) ON DELETE CASCADE,
    channel text CHECK (channel IS NULL OR channel IN ('sms', 'email')),
    phone_sealed bytea,
    phone_verified_at timestamptz,
    pending_channel text CHECK (pending_channel IS NULL OR pending_channel IN ('sms', 'email')),
    pending_phone_sealed bytea,
    updated_at timestamptz NOT NULL
);

CREATE TABLE public.user_one_time_code (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES public.app_user (id) ON DELETE CASCADE,
    channel text NOT NULL CHECK (channel IN ('sms', 'email')),
    purpose text NOT NULL CHECK (purpose IN ('sign_in', 'setup', 'turn_off')),
    code_hash text NOT NULL,
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    attempts smallint NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    used_at timestamptz,
    retired_at timestamptz
);
CREATE INDEX user_one_time_code_user ON public.user_one_time_code (user_id, purpose, created_at);

CREATE TABLE public.user_digital_pin (
    user_id uuid PRIMARY KEY REFERENCES public.app_user (id) ON DELETE CASCADE,
    pin_hash text NOT NULL,
    set_at timestamptz NOT NULL,
    failed_count smallint NOT NULL DEFAULT 0 CHECK (failed_count >= 0),
    locked_at timestamptz,
    last_used_at timestamptz
);
"""


def _sso_and_api_accounts() -> None:
    op.get_bind().exec_driver_sql(_SIGN_IN)
    op.get_bind().exec_driver_sql(_SSO_CODES_PIN)


# --- templates_and_mailboxes: owned by the templates_and_mailboxes area; edit only this function ---
# The organization's own voice scripts and letter templates, with every version kept, and
# the mailboxes it sets up for the product to read (no secret is kept here).
_TEMPLATES_AND_MAILBOXES = """
CREATE TABLE public.messaging_library_templates (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('voice', 'letter')),
    use text NOT NULL CHECK (length(use) BETWEEN 1 AND 40),
    name text NOT NULL CHECK (length(name) BETWEEN 2 AND 120),
    title text NOT NULL DEFAULT '' CHECK (length(title) <= 120),
    body text NOT NULL CHECK (length(body) BETWEEN 1 AND 8000),
    document_kind text NOT NULL DEFAULT '' CHECK (length(document_kind) <= 20),
    version integer NOT NULL CHECK (version >= 1),
    active boolean NOT NULL DEFAULT true,
    is_default boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    updated_by uuid
);
CREATE INDEX messaging_library_templates_kind
    ON public.messaging_library_templates (tenant_id, kind, use);
CREATE UNIQUE INDEX messaging_library_templates_one_default
    ON public.messaging_library_templates (tenant_id, kind, use) WHERE is_default;

CREATE TABLE public.messaging_library_versions (
    template_id uuid NOT NULL REFERENCES public.messaging_library_templates (id),
    version integer NOT NULL CHECK (version >= 1),
    tenant_id uuid NOT NULL,
    name text NOT NULL,
    title text NOT NULL DEFAULT '',
    body text NOT NULL,
    saved_at timestamptz NOT NULL,
    saved_by uuid,
    PRIMARY KEY (template_id, version)
);

CREATE TABLE public.integrations_mailboxes (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    purpose text NOT NULL CHECK (purpose IN ('fax', 'intake', 'leads')),
    address text NOT NULL CHECK (length(address) BETWEEN 3 AND 254),
    folder text NOT NULL DEFAULT '' CHECK (length(folder) <= 200),
    enabled boolean NOT NULL DEFAULT false,
    checked_at timestamptz,
    check_state text NOT NULL DEFAULT 'never'
        CHECK (check_state IN ('never', 'ok', 'failed', 'not_set_up')),
    check_problem text NOT NULL DEFAULT '' CHECK (length(check_problem) <= 500),
    folders text[] NOT NULL DEFAULT '{}',
    switched_on_at timestamptz,
    read_through timestamptz,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    created_by uuid,
    updated_by uuid,
    UNIQUE (tenant_id, purpose, address)
);
"""


def _templates_and_mailboxes() -> None:
    op.get_bind().exec_driver_sql(_TEMPLATES_AND_MAILBOXES)


# --- audit: owned by the audit area; edit only this function ---
_AUDIT = """
CREATE TABLE public.record_changes (
    id uuid PRIMARY KEY,
    occurred_at timestamptz NOT NULL,
    actor_kind text NOT NULL CHECK (actor_kind IN ('user', 'staff', 'system')),
    actor_id uuid,
    record_type text NOT NULL CHECK (length(record_type) BETWEEN 1 AND 80),
    record_id text NOT NULL CHECK (length(record_id) <= 200),
    action text NOT NULL CHECK (action IN ('added', 'changed', 'removed')),
    fields text[] NOT NULL DEFAULT '{}'
);
CREATE INDEX record_changes_time ON public.record_changes (occurred_at);
CREATE INDEX record_changes_record ON public.record_changes (record_type, record_id);
CREATE INDEX record_changes_actor ON public.record_changes (actor_id, occurred_at);

CREATE TABLE public.record_changes_archive (LIKE public.record_changes INCLUDING ALL);

-- A trail row is never changed; it is only moved to the archive by the keep-days job.
CREATE FUNCTION public.record_changes_refuse_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'the change trail is not changed';
END;
$$;
CREATE TRIGGER record_changes_no_update BEFORE UPDATE ON public.record_changes
    FOR EACH ROW EXECUTE FUNCTION public.record_changes_refuse_update();
CREATE TRIGGER record_changes_archive_no_update BEFORE UPDATE ON public.record_changes_archive
    FOR EACH ROW EXECUTE FUNCTION public.record_changes_refuse_update();

CREATE TABLE public.audit_trail_settings (
    tenant_id uuid PRIMARY KEY,
    keep_days integer CHECK (keep_days IS NULL OR keep_days IN (365, 730, 1095, 2555)),
    updated_at timestamptz NOT NULL,
    updated_by uuid NOT NULL
);
"""


def _audit() -> None:
    op.get_bind().exec_driver_sql(_AUDIT)


# --- crm: owned by the crm area; edit only this function ---
_CRM = """
CREATE TABLE public.crm_opportunity_stages (
    tenant_id uuid NOT NULL,
    key text NOT NULL,
    label text NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('open', 'won', 'lost')),
    probability smallint NOT NULL CHECK (probability BETWEEN 0 AND 100),
    position smallint NOT NULL,
    PRIMARY KEY (tenant_id, key)
);

CREATE TABLE public.crm_opportunities (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    account_id uuid NOT NULL REFERENCES public.crm_accounts (id),
    name text NOT NULL,
    stage text NOT NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    owner_user_id uuid,
    lead_source text NOT NULL DEFAULT 'other',
    business_type text NOT NULL DEFAULT 'new',
    probability smallint NOT NULL DEFAULT 0 CHECK (probability BETWEEN 0 AND 100),
    amount numeric(12, 2) NOT NULL DEFAULT 0 CHECK (amount >= 0),
    expected_close date,
    next_step text NOT NULL DEFAULT '',
    competitors text[] NOT NULL DEFAULT '{}',
    products text[] NOT NULL DEFAULT '{}',
    approval text NOT NULL DEFAULT 'none'
        CHECK (approval IN ('none', 'pending', 'approved', 'rejected')),
    submitted_by uuid,
    submitted_at timestamptz,
    decided_by uuid,
    decided_at timestamptz,
    decision_reason text NOT NULL DEFAULT '',
    closed_at timestamptz,
    created_by uuid
);
CREATE INDEX crm_opportunities_account_idx ON public.crm_opportunities (tenant_id, account_id);
CREATE INDEX crm_opportunities_stage_idx ON public.crm_opportunities (tenant_id, stage);
CREATE INDEX crm_opportunities_pending_idx ON public.crm_opportunities (tenant_id)
    WHERE approval = 'pending';

CREATE TABLE public.crm_opportunity_changes (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    opportunity_id uuid NOT NULL REFERENCES public.crm_opportunities (id),
    at timestamptz NOT NULL,
    by uuid,
    action text NOT NULL,
    fields text[] NOT NULL DEFAULT '{}',
    from_stage text NOT NULL DEFAULT '',
    to_stage text NOT NULL DEFAULT '',
    reason text NOT NULL DEFAULT ''
);
CREATE INDEX crm_opportunity_changes_idx
    ON public.crm_opportunity_changes (tenant_id, opportunity_id, at);
CREATE TRIGGER crm_opportunity_changes_kept
    BEFORE UPDATE OR DELETE ON public.crm_opportunity_changes
    FOR EACH ROW EXECUTE FUNCTION public.crm_kept();

CREATE TABLE public.crm_task_comments (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    task_id uuid NOT NULL,
    account_id uuid NOT NULL REFERENCES public.crm_accounts (id),
    text_sealed bytea NOT NULL,
    by uuid NOT NULL,
    at timestamptz NOT NULL
);
CREATE INDEX crm_task_comments_task_idx ON public.crm_task_comments (tenant_id, task_id, at);
CREATE TRIGGER crm_task_comments_kept
    BEFORE UPDATE OR DELETE ON public.crm_task_comments
    FOR EACH ROW EXECUTE FUNCTION public.crm_kept();

CREATE TABLE public.crm_check_ins (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    plan_id uuid NOT NULL,
    stop_id uuid NOT NULL,
    latitude double precision NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude double precision NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    accuracy_m integer NOT NULL DEFAULT 0,
    at timestamptz NOT NULL,
    by uuid NOT NULL
);
CREATE INDEX crm_check_ins_plan_idx ON public.crm_check_ins (tenant_id, plan_id, at);
CREATE TRIGGER crm_check_ins_kept
    BEFORE UPDATE OR DELETE ON public.crm_check_ins
    FOR EACH ROW EXECUTE FUNCTION public.crm_kept();

CREATE TABLE public.crm_account_places (
    tenant_id uuid NOT NULL,
    account_id uuid NOT NULL REFERENCES public.crm_accounts (id),
    latitude double precision NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude double precision NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    label text NOT NULL DEFAULT '',
    at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, account_id)
);
"""


def _crm() -> None:
    op.get_bind().exec_driver_sql(_CRM)


# --- reporting: owned by the reporting area; edit only this function ---
_REPORTING = """
CREATE TABLE public.reporting_trend_points (
    tenant_id uuid NOT NULL,
    report_id text NOT NULL CHECK (length(report_id) BETWEEN 1 AND 80),
    day date NOT NULL,
    bucket text NOT NULL CHECK (length(bucket) <= 120),
    value bigint NOT NULL,
    PRIMARY KEY (tenant_id, report_id, day, bucket)
);
"""


def _reporting() -> None:
    op.get_bind().exec_driver_sql(_REPORTING)


# --- workqueue: owned by the workqueue area; edit only this function ---
_WORKQUEUE = """
CREATE FUNCTION public.workqueue_kept() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'this record cannot be changed' USING ERRCODE = 'restrict_violation';
END;
$$;

ALTER TABLE public.workqueue_tasks ADD COLUMN bucket text NOT NULL DEFAULT '';
ALTER TABLE public.workqueue_items ADD COLUMN bucket text NOT NULL DEFAULT '';
CREATE INDEX workqueue_tasks_bucket_idx ON public.workqueue_tasks (tenant_id, bucket)
    WHERE status = 'open' AND bucket <> '';
CREATE INDEX workqueue_items_bucket_idx ON public.workqueue_items (tenant_id, bucket)
    WHERE state = 'open' AND bucket <> '';

CREATE TABLE public.workqueue_note_comments (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    note_id uuid NOT NULL REFERENCES public.workqueue_notes (id),
    text_sealed bytea NOT NULL,
    created_by uuid NOT NULL,
    created_at timestamptz NOT NULL
);
CREATE INDEX workqueue_note_comments_note_idx
    ON public.workqueue_note_comments (tenant_id, note_id, created_at);
CREATE TRIGGER workqueue_note_comments_kept
    BEFORE UPDATE OR DELETE ON public.workqueue_note_comments
    FOR EACH ROW EXECUTE FUNCTION public.workqueue_kept();

CREATE TABLE public.workqueue_note_reason_links (
    tenant_id uuid NOT NULL,
    note_type text NOT NULL,
    reasons text[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (tenant_id, note_type)
);

CREATE TABLE public.workqueue_person_buckets (
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    buckets text[] NOT NULL DEFAULT '{}',
    updated_by uuid NOT NULL,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, user_id)
);

CREATE TABLE public.workqueue_settings (
    tenant_id uuid PRIMARY KEY,
    enforce_buckets boolean NOT NULL DEFAULT false,
    reminders_on boolean NOT NULL DEFAULT true,
    remind_hours_before integer NOT NULL DEFAULT 24
        CONSTRAINT workqueue_settings_hours CHECK (remind_hours_before BETWEEN 1 AND 168),
    email_reminders boolean NOT NULL DEFAULT false,
    updated_by uuid,
    updated_at timestamptz
);

CREATE TABLE public.workqueue_queues (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    key text NOT NULL,
    name text NOT NULL,
    rule text NOT NULL CONSTRAINT workqueue_queues_rule
        CHECK (rule IN ('round_robin', 'fewest_open')),
    manager_id uuid,
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL,
    CONSTRAINT workqueue_queues_key UNIQUE (tenant_id, key)
);

CREATE TABLE public.workqueue_queue_shifts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    queue_id uuid NOT NULL REFERENCES public.workqueue_queues (id),
    name text NOT NULL,
    days smallint[] NOT NULL,
    starts time NOT NULL,
    ends time NOT NULL,
    time_zone text NOT NULL,
    branch_id uuid,
    members uuid[] NOT NULL DEFAULT '{}',
    active boolean NOT NULL DEFAULT true,
    CONSTRAINT workqueue_queue_shifts_days CHECK (days <@ ARRAY[0, 1, 2, 3, 4, 5, 6]::smallint[]),
    CONSTRAINT workqueue_queue_shifts_span CHECK (starts <> ends)
);
CREATE INDEX workqueue_queue_shifts_queue_idx ON public.workqueue_queue_shifts (tenant_id, queue_id);

CREATE TABLE public.workqueue_assignments (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    queue_key text NOT NULL,
    target_type text NOT NULL CONSTRAINT workqueue_assignments_target
        CHECK (target_type IN ('task', 'item')),
    target_id uuid NOT NULL,
    assigned_to uuid,
    rule text NOT NULL,
    reason text NOT NULL,
    at timestamptz NOT NULL,
    by_user uuid
);
CREATE INDEX workqueue_assignments_queue_idx
    ON public.workqueue_assignments (tenant_id, queue_key, at DESC);
CREATE TRIGGER workqueue_assignments_kept
    BEFORE UPDATE OR DELETE ON public.workqueue_assignments
    FOR EACH ROW EXECUTE FUNCTION public.workqueue_kept();

CREATE TABLE public.workqueue_reminders (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    task_id uuid NOT NULL REFERENCES public.workqueue_tasks (id),
    user_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT workqueue_reminders_kind CHECK (kind IN ('due_soon', 'overdue')),
    due_on text NOT NULL,
    created_at timestamptz NOT NULL,
    read_at timestamptz,
    snoozed_until timestamptz,
    CONSTRAINT workqueue_reminders_once UNIQUE (task_id, kind, due_on)
);
CREATE INDEX workqueue_reminders_person_idx
    ON public.workqueue_reminders (tenant_id, user_id, created_at DESC);
"""


def _workqueue() -> None:
    op.get_bind().exec_driver_sql(_WORKQUEUE)


# --- workflows: owned by the workflows area; edit only this function ---
def _workflows() -> None:
    # Stage messages: a rule prepares a text, an email or a note when a record enters a
    # stage; the message waits for a person unless the rule sends automatically. Problems
    # are what a running workflow could not do on its own. History and problems are only
    # ever added. No key points into another module's tables.
    op.get_bind().exec_driver_sql(
        """
CREATE TABLE public.workflows_stage_rules (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    record_type text NOT NULL,
    stage text NOT NULL,
    channel text NOT NULL CONSTRAINT workflows_stage_rules_channel
        CHECK (channel IN ('text', 'email', 'note')),
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
    body text NOT NULL DEFAULT '' CHECK (length(body) <= 1500),
    send_automatically boolean NOT NULL DEFAULT false,
    active boolean NOT NULL DEFAULT true,
    automatic_by uuid,
    created_at timestamptz NOT NULL,
    created_by uuid NOT NULL,
    updated_at timestamptz NOT NULL,
    updated_by uuid NOT NULL,
    CONSTRAINT workflows_stage_rules_automatic
        CHECK (NOT send_automatically OR automatic_by IS NOT NULL)
);
CREATE INDEX workflows_stage_rules_stage_idx
    ON public.workflows_stage_rules (tenant_id, record_type, stage) WHERE active;

CREATE TABLE public.workflows_stage_rule_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    rule_id uuid NOT NULL REFERENCES public.workflows_stage_rules (id),
    at timestamptz NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    action text NOT NULL CONSTRAINT workflows_stage_rule_history_action CHECK (action IN
        ('created', 'changed', 'automatic_on', 'automatic_off', 'switched_off')),
    by_user uuid NOT NULL,
    note text NOT NULL DEFAULT ''
);
CREATE INDEX workflows_stage_rule_history_rule_idx
    ON public.workflows_stage_rule_history (tenant_id, rule_id, at, seq);

CREATE TABLE public.workflows_stage_messages (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    rule_id uuid NOT NULL REFERENCES public.workflows_stage_rules (id),
    instance_id uuid NOT NULL REFERENCES public.workflows_instances (id),
    record_type text NOT NULL,
    record_id uuid NOT NULL,
    from_stage text,
    to_stage text NOT NULL,
    channel text NOT NULL CHECK (channel IN ('text', 'email', 'note')),
    body text NOT NULL CHECK (length(body) <= 1500),
    status text NOT NULL CONSTRAINT workflows_stage_messages_status
        CHECK (status IN ('waiting', 'queued', 'sent', 'not_sent', 'turned_down')),
    automatic boolean NOT NULL,
    prepared_at timestamptz NOT NULL,
    decided_by uuid,
    decided_at timestamptz,
    sent_at timestamptz,
    problem text NOT NULL DEFAULT '',
    message_id uuid
);
CREATE INDEX workflows_stage_messages_status_idx
    ON public.workflows_stage_messages (tenant_id, status, prepared_at);
CREATE INDEX workflows_stage_messages_instance_idx
    ON public.workflows_stage_messages (tenant_id, instance_id, prepared_at);

CREATE TABLE public.workflows_instance_problems (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    instance_id uuid NOT NULL REFERENCES public.workflows_instances (id),
    at timestamptz NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    kind text NOT NULL CONSTRAINT workflows_instance_problems_kind
        CHECK (kind IN ('timer_refused', 'message_not_sent')),
    detail text NOT NULL CHECK (length(detail) <= 300)
);
CREATE INDEX workflows_instance_problems_instance_idx
    ON public.workflows_instance_problems (tenant_id, instance_id, at DESC);
CREATE INDEX workflows_instances_changed_idx
    ON public.workflows_instances (tenant_id, updated_at DESC);

CREATE FUNCTION public.workflows_only_added() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'workflow history and problems are never changed';
END;
$$;
CREATE TRIGGER workflows_stage_rule_history_only_added
    BEFORE UPDATE OR DELETE ON public.workflows_stage_rule_history
    FOR EACH ROW EXECUTE FUNCTION public.workflows_only_added();
CREATE TRIGGER workflows_instance_problems_only_added
    BEFORE UPDATE OR DELETE ON public.workflows_instance_problems
    FOR EACH ROW EXECUTE FUNCTION public.workflows_only_added();
"""
    )


# --- ai: owned by the ai area; edit only this function ---
_AI = """
CREATE TABLE public.ai_copilot_conversations (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    title text NOT NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    archived boolean NOT NULL DEFAULT false
);
CREATE INDEX ai_copilot_conversations_user_idx
    ON public.ai_copilot_conversations (tenant_id, user_id, archived, updated_at DESC);

CREATE TABLE public.ai_copilot_messages (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    conversation_id uuid NOT NULL REFERENCES public.ai_copilot_conversations (id),
    role text NOT NULL CHECK (role IN ('person', 'copilot')),
    body_sealed bytea NOT NULL,
    at timestamptz NOT NULL
);
CREATE INDEX ai_copilot_messages_conversation_idx
    ON public.ai_copilot_messages (tenant_id, conversation_id, at);
"""


def _ai() -> None:
    op.get_bind().exec_driver_sql(_AI)


# --- ai_agents: owned by the ai_agents area; edit only this function ---
def _ai_agents() -> None:
    # The AI agents' proposals: an agent only drafts; a person sends, books, asks the payer
    # or saves. The draft and what it was drawn from are sealed (they may name a patient's
    # health). No key points into another module's tables.
    op.get_bind().exec_driver_sql(
        """
CREATE TABLE public.ai_agent_proposals (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    agent text NOT NULL CONSTRAINT ai_agent_proposals_agent
        CHECK (agent IN ('insurance', 'appointment', 'communication', 'summary')),
    record_type text NOT NULL,
    record_id uuid NOT NULL,
    status text NOT NULL CONSTRAINT ai_agent_proposals_status
        CHECK (status IN ('waiting', 'done', 'failed', 'turned_down')),
    title text NOT NULL CHECK (length(title) <= 200),
    body_sealed bytea NOT NULL,
    details_sealed bytea NOT NULL,
    model text NOT NULL DEFAULT '',
    asked_by uuid NOT NULL,
    asked_at timestamptz NOT NULL,
    decided_by uuid,
    decided_at timestamptz,
    choice text NOT NULL DEFAULT '',
    outcome_type text NOT NULL DEFAULT '',
    outcome_id text NOT NULL DEFAULT '',
    problem text NOT NULL DEFAULT '' CHECK (length(problem) <= 300),
    CONSTRAINT ai_agent_proposals_decided
        CHECK ((status = 'waiting') = (decided_at IS NULL))
);
CREATE INDEX ai_agent_proposals_list_idx
    ON public.ai_agent_proposals (tenant_id, status, asked_at DESC);
CREATE INDEX ai_agent_proposals_record_idx
    ON public.ai_agent_proposals (tenant_id, record_type, record_id, asked_at DESC);
"""
    )


# --- loader: owned by the loader area; edit only this function ---
_LOADER = """
CREATE TABLE public.loader_batches (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT loader_batches_kind CHECK (kind ~ '^[a-z_]{1,40}$'),
    file_name text NOT NULL CONSTRAINT loader_batches_file CHECK (length(file_name) <= 200),
    source text NOT NULL CONSTRAINT loader_batches_source CHECK (source IN ('upload', 's3')),
    source_bucket text NOT NULL DEFAULT '',
    source_key text NOT NULL DEFAULT '' CONSTRAINT loader_batches_key
        CHECK (length(source_key) <= 500),
    header jsonb NOT NULL,
    mapping jsonb NOT NULL,
    dropped jsonb NOT NULL DEFAULT '[]',
    row_count integer NOT NULL CONSTRAINT loader_batches_rows CHECK (row_count >= 0),
    error_rows integer NOT NULL DEFAULT 0,
    status text NOT NULL CONSTRAINT loader_batches_status
        CHECK (status IN ('staged', 'validated', 'loaded', 'reconciled', 'cleared')),
    file_problems jsonb NOT NULL DEFAULT '[]',
    estimate jsonb NOT NULL DEFAULT '{}',
    loaded_counts jsonb NOT NULL DEFAULT '{}',
    reconciled_counts jsonb NOT NULL DEFAULT '{}',
    validated_run_id uuid REFERENCES public.loader_runs (id),
    load_run_id uuid REFERENCES public.loader_runs (id),
    reconcile_run_id uuid REFERENCES public.loader_runs (id),
    created_by text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    keep_until timestamptz NOT NULL,
    cleared_at timestamptz,
    cleared_reason text NOT NULL DEFAULT '',
    job jsonb NOT NULL DEFAULT '{}',
    job_state text NOT NULL DEFAULT 'idle' CONSTRAINT loader_batches_job_state
        CHECK (job_state IN ('idle', 'queued', 'running', 'done', 'failed')),
    job_heartbeat_at timestamptz,
    job_phase text NOT NULL DEFAULT '',
    job_done integer NOT NULL DEFAULT 0,
    job_total integer NOT NULL DEFAULT 0
);
CREATE INDEX loader_batches_jobs_idx ON public.loader_batches (tenant_id, job_state)
    WHERE job_state IN ('queued', 'running');
CREATE INDEX loader_batches_list_idx ON public.loader_batches (tenant_id, created_at DESC);
CREATE INDEX loader_batches_due_idx ON public.loader_batches (tenant_id, keep_until)
    WHERE status <> 'cleared';

CREATE TABLE public.loader_batch_rows (
    tenant_id uuid NOT NULL,
    batch_id uuid NOT NULL REFERENCES public.loader_batches (id),
    line integer NOT NULL CONSTRAINT loader_batch_rows_line CHECK (line >= 2),
    cells bytea NOT NULL,
    problems jsonb NOT NULL DEFAULT '[]',
    has_problems boolean NOT NULL DEFAULT false,
    edited boolean NOT NULL DEFAULT false,
    PRIMARY KEY (batch_id, line)
);
CREATE INDEX loader_batch_rows_problems_idx ON public.loader_batch_rows (batch_id, line)
    WHERE has_problems;
"""


def _loader() -> None:
    op.get_bind().exec_driver_sql(_LOADER)
