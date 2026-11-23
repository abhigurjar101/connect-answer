-- platform baseline. Generated from the shared database at 20261118_0021; edit by adding a revision.

CREATE TABLE public.concierge_leads (
    id uuid NOT NULL,
    created_at timestamp with time zone NOT NULL,
    source text NOT NULL,
    status text DEFAULT 'new'::text NOT NULL,
    name text DEFAULT ''::text NOT NULL,
    email text DEFAULT ''::text NOT NULL,
    phone text DEFAULT ''::text NOT NULL,
    company text DEFAULT ''::text NOT NULL,
    interest text DEFAULT ''::text NOT NULL,
    message text DEFAULT ''::text NOT NULL,
    notified_at timestamp with time zone,
    CONSTRAINT concierge_leads_source CHECK ((source = ANY (ARRAY['contact_form'::text, 'chat'::text, 'call_booking'::text, 'voice_call'::text]))),
    CONSTRAINT concierge_leads_status CHECK ((status = ANY (ARRAY['new'::text, 'contacted'::text, 'qualified'::text, 'closed'::text])))
);

CREATE TABLE public.concierge_voice_calls (
    id uuid NOT NULL,
    created_at timestamp with time zone NOT NULL,
    phone text NOT NULL,
    first_name text NOT NULL,
    consent_version text NOT NULL,
    consented_at timestamp with time zone NOT NULL,
    client_hash text NOT NULL,
    status text NOT NULL,
    provider_call_id text,
    failure_reason text,
    CONSTRAINT concierge_voice_calls_status CHECK ((status = ANY (ARRAY['requested'::text, 'placed'::text, 'failed'::text])))
);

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

ALTER TABLE ONLY public.concierge_leads
    ADD CONSTRAINT concierge_leads_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.concierge_voice_calls
    ADD CONSTRAINT concierge_voice_calls_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.messaging_inbox
    ADD CONSTRAINT messaging_inbox_dedupe UNIQUE (tenant_id, message_id);

ALTER TABLE ONLY public.messaging_inbox
    ADD CONSTRAINT messaging_inbox_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.messaging_outbox
    ADD CONSTRAINT messaging_outbox_pkey PRIMARY KEY (id);

CREATE INDEX concierge_leads_created_idx ON public.concierge_leads USING btree (created_at);

CREATE INDEX concierge_leads_email_idx ON public.concierge_leads USING btree (email);

CREATE INDEX concierge_leads_status_idx ON public.concierge_leads USING btree (status, created_at);

CREATE INDEX concierge_voice_calls_created_idx ON public.concierge_voice_calls USING btree (created_at);

CREATE INDEX concierge_voice_calls_phone_idx ON public.concierge_voice_calls USING btree (phone, created_at);

CREATE INDEX messaging_outbox_unpublished_idx ON public.messaging_outbox USING btree (occurred_at) WHERE (published_at IS NULL);

GRANT USAGE ON SCHEMA public TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.concierge_leads TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.concierge_voice_calls TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.messaging_inbox TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.messaging_outbox TO connect_app;
