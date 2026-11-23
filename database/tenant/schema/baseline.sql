-- tenant baseline. Generated from the shared database at 20261118_0021; edit by adding a revision.

CREATE TABLE public.messaging_inbox (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    message_id uuid NOT NULL,
    received_at timestamp with time zone NOT NULL
);

CREATE TABLE public.messaging_outbox (
    id uuid NOT NULL,
    tenant_id uuid,
    event_type text NOT NULL,
    payload jsonb NOT NULL,
    occurred_at timestamp with time zone NOT NULL,
    published_at timestamp with time zone,
    attempts integer DEFAULT 0 NOT NULL,
    next_attempt_at timestamp with time zone,
    failed_at timestamp with time zone
);

CREATE TABLE public.sales_agents (
    tenant_id uuid NOT NULL,
    hired_at timestamp with time zone NOT NULL,
    hired_by uuid NOT NULL,
    agent_name text NOT NULL,
    business_name text DEFAULT ''::text NOT NULL,
    from_name text DEFAULT ''::text NOT NULL,
    reply_to text DEFAULT ''::text NOT NULL,
    mailing_address text DEFAULT ''::text NOT NULL,
    time_zone text NOT NULL,
    mode text NOT NULL,
    test_mode boolean DEFAULT true NOT NULL,
    test_address text DEFAULT ''::text NOT NULL,
    follow_up_gap_days integer NOT NULL,
    max_touches integer NOT NULL,
    daily_cap integer NOT NULL,
    window_start text NOT NULL,
    window_end text NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    running boolean DEFAULT false NOT NULL,
    track_opens boolean DEFAULT true NOT NULL,
    summary text DEFAULT 'off'::text NOT NULL,
    summary_sent_on date,
    signature text DEFAULT ''::text NOT NULL,
    booking_url text DEFAULT ''::text NOT NULL,
    hot_on text DEFAULT 'interested,call_request,question,booking_click'::text NOT NULL,
    notify_emails text DEFAULT ''::text NOT NULL,
    report_emails text DEFAULT ''::text NOT NULL,
    append_booking boolean DEFAULT true NOT NULL,
    weekly_report boolean DEFAULT true NOT NULL,
    CONSTRAINT sales_agents_daily_cap CHECK (((daily_cap >= 1) AND (daily_cap <= 200))),
    CONSTRAINT sales_agents_gap CHECK (((follow_up_gap_days >= 1) AND (follow_up_gap_days <= 30))),
    CONSTRAINT sales_agents_max_touches CHECK (((max_touches >= 1) AND (max_touches <= 10))),
    CONSTRAINT sales_agents_mode CHECK ((mode = ANY (ARRAY['manual'::text, 'automatic'::text]))),
    CONSTRAINT sales_agents_summary CHECK ((summary = ANY (ARRAY['off'::text, 'daily'::text, 'weekly'::text])))
);

CREATE TABLE public.sales_ai_usage (
    tenant_id uuid NOT NULL,
    period text NOT NULL,
    kind text NOT NULL,
    uses integer NOT NULL
);

CREATE TABLE public.sales_brain_crawls (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    url text NOT NULL,
    status text NOT NULL,
    pages_found integer DEFAULT 0 NOT NULL,
    pages_read integer DEFAULT 0 NOT NULL,
    facts_added integer DEFAULT 0 NOT NULL,
    error text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    started_at timestamp with time zone,
    finished_at timestamp with time zone,
    heartbeat_at timestamp with time zone,
    CONSTRAINT sales_brain_crawls_status CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'done'::text, 'failed'::text])))
);

CREATE TABLE public.sales_brain_facts (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    kind text NOT NULL,
    text text NOT NULL,
    source_id uuid,
    pinned boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT sales_brain_facts_kind CHECK ((kind = ANY (ARRAY['about'::text, 'offer'::text, 'proof'::text, 'objection'::text, 'faq'::text, 'how'::text, 'audience'::text, 'team'::text, 'contact'::text, 'other'::text]))),
    CONSTRAINT sales_brain_facts_len CHECK (((char_length(text) >= 1) AND (char_length(text) <= 600)))
);

CREATE TABLE public.sales_brain_pages (
    tenant_id uuid NOT NULL,
    url text NOT NULL,
    content_hash text NOT NULL,
    title text DEFAULT ''::text NOT NULL,
    read_at timestamp with time zone NOT NULL
);

CREATE TABLE public.sales_brain_sources (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    kind text NOT NULL,
    label text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT sales_brain_sources_kind CHECK ((kind = ANY (ARRAY['typed'::text, 'website'::text, 'document'::text])))
);

CREATE TABLE public.sales_business_profiles (
    tenant_id uuid NOT NULL,
    profile text NOT NULL,
    source_url text DEFAULT ''::text NOT NULL,
    updated_at timestamp with time zone NOT NULL
);

CREATE TABLE public.sales_email_templates (
    tenant_id uuid NOT NULL,
    subject text NOT NULL,
    body text NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    updated_by uuid NOT NULL
);

CREATE TABLE public.sales_events (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    send_id uuid NOT NULL,
    lead_id uuid NOT NULL,
    kind text NOT NULL,
    url text DEFAULT ''::text NOT NULL,
    likely_scanner boolean NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT sales_events_kind CHECK ((kind = ANY (ARRAY['open'::text, 'click'::text])))
);

CREATE TABLE public.sales_follow_ups (
    tenant_id uuid NOT NULL,
    touch integer NOT NULL,
    subject text NOT NULL,
    body text NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT sales_follow_ups_touch CHECK (((touch >= 2) AND (touch <= 10)))
);

CREATE TABLE public.sales_group_members (
    group_id uuid NOT NULL,
    lead_id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    added_at timestamp with time zone NOT NULL
);

CREATE TABLE public.sales_groups (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    name text NOT NULL,
    template_id uuid,
    created_at timestamp with time zone NOT NULL
);

CREATE TABLE public.sales_handoffs (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    lead_id uuid NOT NULL,
    reply_id uuid,
    status text NOT NULL,
    meeting_at timestamp with time zone,
    note text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    reason text DEFAULT ''::text NOT NULL,
    team_replied_at timestamp with time zone,
    reminded_at timestamp with time zone,
    notified_at timestamp with time zone,
    CONSTRAINT sales_handoffs_status CHECK ((status = ANY (ARRAY['new'::text, 'accepted'::text, 'scheduled'::text, 'won'::text, 'lost'::text, 'returned'::text])))
);

CREATE TABLE public.sales_leads (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    email text NOT NULL,
    first_name text DEFAULT ''::text NOT NULL,
    last_name text DEFAULT ''::text NOT NULL,
    company text DEFAULT ''::text NOT NULL,
    status text NOT NULL,
    source text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    title text DEFAULT ''::text NOT NULL,
    phone text DEFAULT ''::text NOT NULL,
    website text DEFAULT ''::text NOT NULL,
    city text DEFAULT ''::text NOT NULL,
    industry text DEFAULT ''::text NOT NULL,
    notes text DEFAULT ''::text NOT NULL,
    guessed text DEFAULT ''::text NOT NULL,
    template_id uuid,
    CONSTRAINT sales_leads_email_lower CHECK ((email = lower(email))),
    CONSTRAINT sales_leads_source CHECK ((source = ANY (ARRAY['manual'::text, 'import'::text, 'file'::text]))),
    CONSTRAINT sales_leads_status CHECK ((status = ANY (ARRAY['active'::text, 'do_not_contact'::text, 'unsubscribed'::text, 'bounced'::text, 'replied'::text])))
);

CREATE TABLE public.sales_mailboxes (
    tenant_id uuid NOT NULL,
    client_id text NOT NULL,
    client_secret_sealed text NOT NULL,
    refresh_token_sealed text DEFAULT ''::text NOT NULL,
    address text DEFAULT ''::text NOT NULL,
    state text NOT NULL,
    pending_hash text DEFAULT ''::text NOT NULL,
    pending_expires timestamp with time zone,
    connected_at timestamp with time zone,
    updated_at timestamp with time zone NOT NULL,
    can_read boolean DEFAULT false NOT NULL,
    replies_checked_at timestamp with time zone,
    provider text DEFAULT 'google'::text NOT NULL,
    mailbox_type text DEFAULT 'own'::text NOT NULL,
    connected_user text DEFAULT ''::text NOT NULL,
    personal boolean DEFAULT false NOT NULL,
    wants_read boolean DEFAULT true NOT NULL,
    CONSTRAINT sales_mailboxes_provider CHECK ((provider = ANY (ARRAY['google'::text, 'microsoft'::text]))),
    CONSTRAINT sales_mailboxes_state CHECK ((state = ANY (ARRAY['app_saved'::text, 'connected'::text, 'needs_reconnect'::text, 'needs_it_setup'::text]))),
    CONSTRAINT sales_mailboxes_type CHECK ((mailbox_type = ANY (ARRAY['own'::text, 'shared'::text])))
);

CREATE TABLE public.sales_replies (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    lead_id uuid NOT NULL,
    thread_id text DEFAULT ''::text NOT NULL,
    message_id text DEFAULT ''::text NOT NULL,
    from_address text NOT NULL,
    subject text NOT NULL,
    snippet text NOT NULL,
    kind text NOT NULL,
    received_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT sales_replies_kind CHECK ((kind = ANY (ARRAY['interested'::text, 'call_request'::text, 'question'::text, 'not_now'::text, 'not_interested'::text, 'wrong_person'::text, 'opt_out'::text, 'complaint'::text, 'out_of_office'::text, 'auto_reply'::text, 'bounce'::text, 'other'::text, 'team'::text])))
);

CREATE TABLE public.sales_reports (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    period_start date NOT NULL,
    period_end date NOT NULL,
    data text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    emailed_at timestamp with time zone
);

CREATE TABLE public.sales_sends (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    lead_id uuid,
    touch integer NOT NULL,
    to_address text NOT NULL,
    subject text NOT NULL,
    status text NOT NULL,
    is_test boolean NOT NULL,
    provider_message_id text DEFAULT ''::text NOT NULL,
    error text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    finished_at timestamp with time zone,
    thread_id text DEFAULT ''::text NOT NULL,
    template_id uuid,
    CONSTRAINT sales_sends_status CHECK ((status = ANY (ARRAY['sending'::text, 'sent'::text, 'failed'::text, 'skipped'::text]))),
    CONSTRAINT sales_sends_touch CHECK ((touch >= 1))
);

CREATE TABLE public.sales_style (
    tenant_id uuid NOT NULL,
    rules text NOT NULL,
    updated_at timestamp with time zone NOT NULL
);

CREATE TABLE public.sales_templates (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    name text NOT NULL,
    subject text NOT NULL,
    body text NOT NULL,
    is_default boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL
);

CREATE TABLE public.tenant_branches (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    name text NOT NULL,
    address_line1 text DEFAULT ''::text NOT NULL,
    address_line2 text DEFAULT ''::text NOT NULL,
    city text DEFAULT ''::text NOT NULL,
    state text DEFAULT ''::text NOT NULL,
    postal_code text DEFAULT ''::text NOT NULL,
    phone text DEFAULT ''::text NOT NULL,
    npi text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL
);

CREATE TABLE public.tenant_onboarding_skips (
    tenant_id uuid NOT NULL,
    section text NOT NULL,
    skipped_at timestamp with time zone NOT NULL
);

CREATE TABLE public.tenant_profiles (
    tenant_id uuid NOT NULL,
    legal_name text DEFAULT ''::text NOT NULL,
    tax_id text DEFAULT ''::text NOT NULL,
    npi text DEFAULT ''::text NOT NULL,
    address_line1 text DEFAULT ''::text NOT NULL,
    address_line2 text DEFAULT ''::text NOT NULL,
    city text DEFAULT ''::text NOT NULL,
    state text DEFAULT ''::text NOT NULL,
    postal_code text DEFAULT ''::text NOT NULL,
    go_live_date date,
    updated_at timestamp with time zone NOT NULL,
    updated_by uuid
);

ALTER TABLE ONLY public.messaging_inbox
    ADD CONSTRAINT messaging_inbox_dedupe UNIQUE (tenant_id, message_id);

ALTER TABLE ONLY public.messaging_inbox
    ADD CONSTRAINT messaging_inbox_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.messaging_outbox
    ADD CONSTRAINT messaging_outbox_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.sales_agents
    ADD CONSTRAINT sales_agents_pkey PRIMARY KEY (tenant_id);

ALTER TABLE ONLY public.sales_ai_usage
    ADD CONSTRAINT sales_ai_usage_pkey PRIMARY KEY (tenant_id, period, kind);

ALTER TABLE ONLY public.sales_brain_crawls
    ADD CONSTRAINT sales_brain_crawls_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.sales_brain_facts
    ADD CONSTRAINT sales_brain_facts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.sales_brain_pages
    ADD CONSTRAINT sales_brain_pages_pkey PRIMARY KEY (tenant_id, url);

ALTER TABLE ONLY public.sales_brain_sources
    ADD CONSTRAINT sales_brain_sources_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.sales_business_profiles
    ADD CONSTRAINT sales_business_profiles_pkey PRIMARY KEY (tenant_id);

ALTER TABLE ONLY public.sales_email_templates
    ADD CONSTRAINT sales_email_templates_pkey PRIMARY KEY (tenant_id);

ALTER TABLE ONLY public.sales_events
    ADD CONSTRAINT sales_events_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.sales_follow_ups
    ADD CONSTRAINT sales_follow_ups_pkey PRIMARY KEY (tenant_id, touch);

ALTER TABLE ONLY public.sales_group_members
    ADD CONSTRAINT sales_group_members_pkey PRIMARY KEY (group_id, lead_id);

ALTER TABLE ONLY public.sales_groups
    ADD CONSTRAINT sales_groups_name_unique UNIQUE (tenant_id, name);

ALTER TABLE ONLY public.sales_groups
    ADD CONSTRAINT sales_groups_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.sales_handoffs
    ADD CONSTRAINT sales_handoffs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.sales_leads
    ADD CONSTRAINT sales_leads_email_unique UNIQUE (tenant_id, email);

ALTER TABLE ONLY public.sales_leads
    ADD CONSTRAINT sales_leads_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.sales_mailboxes
    ADD CONSTRAINT sales_mailboxes_pkey PRIMARY KEY (tenant_id);

ALTER TABLE ONLY public.sales_replies
    ADD CONSTRAINT sales_replies_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.sales_reports
    ADD CONSTRAINT sales_reports_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.sales_reports
    ADD CONSTRAINT sales_reports_week_unique UNIQUE (tenant_id, period_start);

ALTER TABLE ONLY public.sales_sends
    ADD CONSTRAINT sales_sends_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.sales_style
    ADD CONSTRAINT sales_style_pkey PRIMARY KEY (tenant_id);

ALTER TABLE ONLY public.sales_templates
    ADD CONSTRAINT sales_templates_name_unique UNIQUE (tenant_id, name);

ALTER TABLE ONLY public.sales_templates
    ADD CONSTRAINT sales_templates_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.tenant_branches
    ADD CONSTRAINT tenant_branches_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.tenant_onboarding_skips
    ADD CONSTRAINT tenant_onboarding_skips_pkey PRIMARY KEY (tenant_id, section);

ALTER TABLE ONLY public.tenant_profiles
    ADD CONSTRAINT tenant_profiles_pkey PRIMARY KEY (tenant_id);

CREATE INDEX messaging_outbox_unpublished_idx ON public.messaging_outbox USING btree (occurred_at) WHERE (published_at IS NULL);

CREATE INDEX sales_brain_crawls_queue_idx ON public.sales_brain_crawls USING btree (status, created_at);

CREATE UNIQUE INDEX sales_brain_facts_once ON public.sales_brain_facts USING btree (tenant_id, md5(lower(text)));

CREATE INDEX sales_brain_facts_tenant_idx ON public.sales_brain_facts USING btree (tenant_id, created_at);

CREATE INDEX sales_events_lead_idx ON public.sales_events USING btree (tenant_id, lead_id, kind);

CREATE INDEX sales_events_recent_idx ON public.sales_events USING btree (tenant_id, created_at);

CREATE INDEX sales_group_members_lead_idx ON public.sales_group_members USING btree (tenant_id, lead_id);

CREATE INDEX sales_handoffs_recent_idx ON public.sales_handoffs USING btree (tenant_id, created_at);

CREATE INDEX sales_leads_list_idx ON public.sales_leads USING btree (tenant_id, status, created_at);

CREATE UNIQUE INDEX sales_replies_message_once ON public.sales_replies USING btree (tenant_id, message_id) WHERE (message_id <> ''::text);

CREATE INDEX sales_replies_recent_idx ON public.sales_replies USING btree (tenant_id, received_at);

CREATE UNIQUE INDEX sales_sends_once ON public.sales_sends USING btree (tenant_id, lead_id, touch) WHERE ((is_test = false) AND (status <> 'failed'::text) AND (lead_id IS NOT NULL));

CREATE INDEX sales_sends_recent_idx ON public.sales_sends USING btree (tenant_id, created_at);

CREATE INDEX sales_sends_thread_idx ON public.sales_sends USING btree (tenant_id, thread_id);

CREATE UNIQUE INDEX sales_templates_one_default ON public.sales_templates USING btree (tenant_id) WHERE is_default;

CREATE INDEX tenant_branches_tenant_idx ON public.tenant_branches USING btree (tenant_id);

ALTER TABLE ONLY public.sales_brain_facts
    ADD CONSTRAINT sales_brain_facts_source_id_fkey FOREIGN KEY (source_id) REFERENCES public.sales_brain_sources(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.sales_events
    ADD CONSTRAINT sales_events_lead_id_fkey FOREIGN KEY (lead_id) REFERENCES public.sales_leads(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.sales_events
    ADD CONSTRAINT sales_events_send_id_fkey FOREIGN KEY (send_id) REFERENCES public.sales_sends(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.sales_group_members
    ADD CONSTRAINT sales_group_members_group_id_fkey FOREIGN KEY (group_id) REFERENCES public.sales_groups(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.sales_group_members
    ADD CONSTRAINT sales_group_members_lead_id_fkey FOREIGN KEY (lead_id) REFERENCES public.sales_leads(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.sales_groups
    ADD CONSTRAINT sales_groups_template_id_fkey FOREIGN KEY (template_id) REFERENCES public.sales_templates(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.sales_handoffs
    ADD CONSTRAINT sales_handoffs_lead_id_fkey FOREIGN KEY (lead_id) REFERENCES public.sales_leads(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.sales_handoffs
    ADD CONSTRAINT sales_handoffs_reply_id_fkey FOREIGN KEY (reply_id) REFERENCES public.sales_replies(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.sales_leads
    ADD CONSTRAINT sales_leads_template_id_fkey FOREIGN KEY (template_id) REFERENCES public.sales_templates(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.sales_replies
    ADD CONSTRAINT sales_replies_lead_id_fkey FOREIGN KEY (lead_id) REFERENCES public.sales_leads(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.sales_sends
    ADD CONSTRAINT sales_sends_lead_id_fkey FOREIGN KEY (lead_id) REFERENCES public.sales_leads(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.sales_sends
    ADD CONSTRAINT sales_sends_template_id_fkey FOREIGN KEY (template_id) REFERENCES public.sales_templates(id) ON DELETE SET NULL;
