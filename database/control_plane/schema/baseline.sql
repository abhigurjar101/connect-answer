-- control_plane baseline. Generated from the shared database at 20261118_0021; edit by adding a revision.

-- Updates updated_at on row changes. Migrations execute this file.

CREATE SCHEMA IF NOT EXISTS connect;

CREATE OR REPLACE FUNCTION connect.touch_updated_at()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  NEW.updated_at = now();
  RETURN NEW;
END;
$$;

CREATE TABLE public.auth_events (
    id uuid NOT NULL,
    occurred_at timestamp with time zone NOT NULL,
    event_type text NOT NULL,
    user_id uuid,
    subject_hash text DEFAULT ''::text NOT NULL,
    client_hash text DEFAULT ''::text NOT NULL
);

CREATE TABLE public.billing_invoices (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    plan_name text NOT NULL,
    amount_cents integer NOT NULL,
    period_start timestamp with time zone NOT NULL,
    period_end timestamp with time zone NOT NULL,
    status text NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    provider_transaction_id text DEFAULT ''::text NOT NULL,
    failure text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    last_attempt_at timestamp with time zone,
    paid_at timestamp with time zone,
    item text DEFAULT ''::text NOT NULL,
    CONSTRAINT billing_invoices_amount CHECK ((amount_cents >= 0)),
    CONSTRAINT billing_invoices_status CHECK ((status = ANY (ARRAY['charging'::text, 'paid'::text, 'failed'::text, 'uncertain'::text, 'void'::text])))
);

ALTER TABLE ONLY public.billing_invoices FORCE ROW LEVEL SECURITY;

CREATE TABLE public.billing_plans (
    id uuid NOT NULL,
    key text NOT NULL,
    name text NOT NULL,
    description text DEFAULT ''::text NOT NULL,
    monthly_price_cents integer NOT NULL,
    trial_days integer DEFAULT 0 NOT NULL,
    active boolean DEFAULT true NOT NULL,
    sort integer DEFAULT 0 NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    kind text DEFAULT 'organization'::text NOT NULL,
    CONSTRAINT billing_plans_kind CHECK ((kind = ANY (ARRAY['organization'::text, 'employee'::text]))),
    CONSTRAINT billing_plans_price CHECK ((monthly_price_cents >= 0)),
    CONSTRAINT billing_plans_trial CHECK ((trial_days >= 0))
);

ALTER TABLE ONLY public.billing_plans FORCE ROW LEVEL SECURITY;

CREATE TABLE public.messaging_inbox (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    message_id uuid NOT NULL,
    received_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.messaging_inbox FORCE ROW LEVEL SECURITY;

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

ALTER TABLE ONLY public.messaging_outbox FORCE ROW LEVEL SECURITY;

CREATE TABLE public.organization_invitations (
    id uuid NOT NULL,
    email text NOT NULL,
    organization_name text NOT NULL,
    organization_type text NOT NULL,
    token_hash text,
    invited_by uuid NOT NULL,
    created_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone,
    accepted_at timestamp with time zone,
    revoked_at timestamp with time zone,
    CONSTRAINT organization_invitations_email_lowercase CHECK ((email = lower(email)))
);

ALTER TABLE ONLY public.organization_invitations FORCE ROW LEVEL SECURITY;

CREATE TABLE public.staff_alerts (
    id uuid NOT NULL,
    rule text NOT NULL,
    subject_key text NOT NULL,
    severity text NOT NULL,
    title text NOT NULL,
    detail text DEFAULT ''::text NOT NULL,
    tenant_id uuid,
    first_seen_at timestamp with time zone NOT NULL,
    last_seen_at timestamp with time zone NOT NULL,
    resolved_at timestamp with time zone,
    acknowledged_at timestamp with time zone,
    acknowledged_by uuid,
    acknowledged_email text DEFAULT ''::text NOT NULL,
    CONSTRAINT staff_alerts_severity CHECK ((severity = ANY (ARRAY['critical'::text, 'warning'::text, 'info'::text])))
);

ALTER TABLE ONLY public.staff_alerts FORCE ROW LEVEL SECURITY;

CREATE TABLE public.staff_audit_log (
    id uuid NOT NULL,
    occurred_at timestamp with time zone NOT NULL,
    actor_id uuid NOT NULL,
    actor_email text NOT NULL,
    action text NOT NULL,
    tenant_id uuid,
    subject text DEFAULT ''::text NOT NULL,
    reason text DEFAULT ''::text NOT NULL,
    details jsonb DEFAULT '{}'::jsonb NOT NULL
);

ALTER TABLE ONLY public.staff_audit_log FORCE ROW LEVEL SECURITY;

CREATE TABLE public.tenant_invitations (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    email text NOT NULL,
    role text NOT NULL,
    token_hash text,
    invited_by uuid NOT NULL,
    created_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone,
    accepted_at timestamp with time zone,
    revoked_at timestamp with time zone,
    CONSTRAINT tenant_invitations_email_lowercase CHECK ((email = lower(email))),
    CONSTRAINT tenant_invitations_role CHECK ((role = ANY (ARRAY['admin'::text, 'member'::text])))
);

ALTER TABLE ONLY public.tenant_invitations FORCE ROW LEVEL SECURITY;

CREATE TABLE public.tenant_memberships (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    role text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT tenant_memberships_role CHECK ((role = ANY (ARRAY['owner'::text, 'admin'::text, 'member'::text])))
);

ALTER TABLE ONLY public.tenant_memberships FORCE ROW LEVEL SECURITY;

CREATE TABLE public.tenant_modules (
    tenant_id uuid NOT NULL,
    module_key text NOT NULL,
    enabled_at timestamp with time zone NOT NULL,
    enabled_by uuid NOT NULL
);

ALTER TABLE ONLY public.tenant_modules FORCE ROW LEVEL SECURITY;

CREATE TABLE public.tenant_payment_methods (
    tenant_id uuid NOT NULL,
    provider_customer_id text NOT NULL,
    provider_payment_method_id text NOT NULL,
    brand text DEFAULT ''::text NOT NULL,
    last4 text DEFAULT ''::text NOT NULL,
    expires text DEFAULT ''::text NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    updated_by uuid NOT NULL,
    CONSTRAINT tenant_payment_methods_last4 CHECK ((char_length(last4) <= 4))
);

ALTER TABLE ONLY public.tenant_payment_methods FORCE ROW LEVEL SECURITY;

CREATE TABLE public.tenant_subscriptions (
    tenant_id uuid NOT NULL,
    plan_id uuid NOT NULL,
    plan_name text NOT NULL,
    status text NOT NULL,
    monthly_price_cents integer NOT NULL,
    started_at timestamp with time zone NOT NULL,
    trial_ends_at timestamp with time zone,
    next_charge_at timestamp with time zone NOT NULL,
    retry_at timestamp with time zone,
    failed_attempts integer DEFAULT 0 NOT NULL,
    last_attempt_at timestamp with time zone,
    canceled_at timestamp with time zone,
    updated_at timestamp with time zone NOT NULL,
    item text DEFAULT ''::text NOT NULL,
    CONSTRAINT tenant_subscriptions_status CHECK ((status = ANY (ARRAY['trialing'::text, 'active'::text, 'past_due'::text, 'canceled'::text])))
);

ALTER TABLE ONLY public.tenant_subscriptions FORCE ROW LEVEL SECURITY;

CREATE TABLE public.tenants (
    id uuid NOT NULL,
    name text NOT NULL,
    slug text NOT NULL,
    healthcare_enabled boolean NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    code text DEFAULT ('CA-'::text || upper(substr(md5((gen_random_uuid())::text), 1, 8))) NOT NULL,
    organization_type text DEFAULT 'business'::text NOT NULL,
    lifecycle_status text DEFAULT 'active'::text NOT NULL,
    approved_at timestamp with time zone,
    go_live_requested_at timestamp with time zone,
    CONSTRAINT tenants_lifecycle_status CHECK ((lifecycle_status = ANY (ARRAY['pending_verification'::text, 'onboarding'::text, 'pending_approval'::text, 'active'::text, 'suspended'::text, 'archived'::text]))),
    CONSTRAINT tenants_organization_type CHECK ((organization_type = ANY (ARRAY['hospital'::text, 'clinic'::text, 'healthcare_group'::text, 'private_practice'::text, 'dme_provider'::text, 'other_healthcare'::text, 'business'::text])))
);

ALTER TABLE ONLY public.tenants FORCE ROW LEVEL SECURITY;

CREATE TABLE public.user_credentials (
    user_id uuid NOT NULL,
    password_hash text NOT NULL,
    updated_at timestamp with time zone NOT NULL
);

CREATE TABLE public.user_sessions (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    token_hash text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    last_seen_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    revoked_at timestamp with time zone,
    user_agent text DEFAULT ''::text NOT NULL,
    client_hash text DEFAULT ''::text NOT NULL
);

CREATE TABLE public.user_tokens (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    purpose text NOT NULL,
    token_hash text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    used_at timestamp with time zone,
    CONSTRAINT user_tokens_purpose CHECK ((purpose = ANY (ARRAY['verify_email'::text, 'reset_password'::text])))
);

CREATE TABLE public.users (
    id uuid NOT NULL,
    email text NOT NULL,
    full_name text NOT NULL,
    phone text DEFAULT ''::text NOT NULL,
    status text DEFAULT 'active'::text NOT NULL,
    email_verified_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    terms_version text DEFAULT ''::text NOT NULL,
    terms_accepted_at timestamp with time zone,
    CONSTRAINT users_email_lowercase CHECK ((email = lower(email))),
    CONSTRAINT users_status CHECK ((status = ANY (ARRAY['active'::text, 'disabled'::text])))
);

ALTER TABLE ONLY public.auth_events
    ADD CONSTRAINT auth_events_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.billing_invoices
    ADD CONSTRAINT billing_invoices_period_unique UNIQUE (tenant_id, item, period_start);

ALTER TABLE ONLY public.billing_invoices
    ADD CONSTRAINT billing_invoices_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.billing_plans
    ADD CONSTRAINT billing_plans_key_unique UNIQUE (key);

ALTER TABLE ONLY public.billing_plans
    ADD CONSTRAINT billing_plans_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.messaging_inbox
    ADD CONSTRAINT messaging_inbox_dedupe UNIQUE (tenant_id, message_id);

ALTER TABLE ONLY public.messaging_inbox
    ADD CONSTRAINT messaging_inbox_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.messaging_outbox
    ADD CONSTRAINT messaging_outbox_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.organization_invitations
    ADD CONSTRAINT organization_invitations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.organization_invitations
    ADD CONSTRAINT organization_invitations_token_unique UNIQUE (token_hash);

ALTER TABLE ONLY public.staff_alerts
    ADD CONSTRAINT staff_alerts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.staff_audit_log
    ADD CONSTRAINT staff_audit_log_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.tenant_invitations
    ADD CONSTRAINT tenant_invitations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.tenant_invitations
    ADD CONSTRAINT tenant_invitations_token_unique UNIQUE (token_hash);

ALTER TABLE ONLY public.tenant_memberships
    ADD CONSTRAINT tenant_memberships_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.tenant_memberships
    ADD CONSTRAINT tenant_memberships_user_unique UNIQUE (tenant_id, user_id);

ALTER TABLE ONLY public.tenant_modules
    ADD CONSTRAINT tenant_modules_pkey PRIMARY KEY (tenant_id, module_key);

ALTER TABLE ONLY public.tenant_payment_methods
    ADD CONSTRAINT tenant_payment_methods_pkey PRIMARY KEY (tenant_id);

ALTER TABLE ONLY public.tenant_subscriptions
    ADD CONSTRAINT tenant_subscriptions_pkey PRIMARY KEY (tenant_id, item);

ALTER TABLE ONLY public.tenants
    ADD CONSTRAINT tenants_code_unique UNIQUE (code);

ALTER TABLE ONLY public.tenants
    ADD CONSTRAINT tenants_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.tenants
    ADD CONSTRAINT tenants_slug_unique UNIQUE (slug);

ALTER TABLE ONLY public.user_credentials
    ADD CONSTRAINT user_credentials_pkey PRIMARY KEY (user_id);

ALTER TABLE ONLY public.user_sessions
    ADD CONSTRAINT user_sessions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.user_sessions
    ADD CONSTRAINT user_sessions_token_unique UNIQUE (token_hash);

ALTER TABLE ONLY public.user_tokens
    ADD CONSTRAINT user_tokens_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.user_tokens
    ADD CONSTRAINT user_tokens_token_unique UNIQUE (token_hash);

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_email_unique UNIQUE (email);

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);

CREATE INDEX auth_events_client_idx ON public.auth_events USING btree (event_type, client_hash, occurred_at);

CREATE INDEX auth_events_subject_idx ON public.auth_events USING btree (event_type, subject_hash, occurred_at);

CREATE INDEX auth_events_user_idx ON public.auth_events USING btree (user_id);

CREATE INDEX billing_invoices_status_idx ON public.billing_invoices USING btree (status);

CREATE INDEX messaging_outbox_unpublished_idx ON public.messaging_outbox USING btree (occurred_at) WHERE (published_at IS NULL);

CREATE UNIQUE INDEX organization_invitations_open_unique ON public.organization_invitations USING btree (email) WHERE ((accepted_at IS NULL) AND (revoked_at IS NULL));

CREATE UNIQUE INDEX staff_alerts_open_unique ON public.staff_alerts USING btree (rule, subject_key) WHERE (resolved_at IS NULL);

CREATE INDEX staff_alerts_seen_idx ON public.staff_alerts USING btree (last_seen_at);

CREATE INDEX staff_audit_log_tenant_idx ON public.staff_audit_log USING btree (tenant_id, occurred_at);

CREATE INDEX staff_audit_log_time_idx ON public.staff_audit_log USING btree (occurred_at);

CREATE UNIQUE INDEX tenant_invitations_open_unique ON public.tenant_invitations USING btree (tenant_id, email) WHERE ((accepted_at IS NULL) AND (revoked_at IS NULL));

CREATE INDEX tenant_invitations_tenant_idx ON public.tenant_invitations USING btree (tenant_id);

CREATE INDEX tenant_memberships_tenant_idx ON public.tenant_memberships USING btree (tenant_id);

CREATE INDEX tenant_subscriptions_due_idx ON public.tenant_subscriptions USING btree (status, next_charge_at);

CREATE INDEX tenants_lifecycle_idx ON public.tenants USING btree (lifecycle_status);

CREATE INDEX user_sessions_expires_idx ON public.user_sessions USING btree (expires_at);

CREATE INDEX user_sessions_user_idx ON public.user_sessions USING btree (user_id);

CREATE INDEX user_tokens_user_idx ON public.user_tokens USING btree (user_id, purpose);

CREATE TRIGGER tenants_touch_updated_at BEFORE UPDATE ON public.tenants FOR EACH ROW EXECUTE FUNCTION connect.touch_updated_at();

ALTER TABLE ONLY public.billing_invoices
    ADD CONSTRAINT billing_invoices_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tenant_invitations
    ADD CONSTRAINT tenant_invitations_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tenant_memberships
    ADD CONSTRAINT tenant_memberships_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);

ALTER TABLE ONLY public.tenant_modules
    ADD CONSTRAINT tenant_modules_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tenant_payment_methods
    ADD CONSTRAINT tenant_payment_methods_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tenant_subscriptions
    ADD CONSTRAINT tenant_subscriptions_plan_id_fkey FOREIGN KEY (plan_id) REFERENCES public.billing_plans(id);

ALTER TABLE ONLY public.tenant_subscriptions
    ADD CONSTRAINT tenant_subscriptions_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.user_credentials
    ADD CONSTRAINT user_credentials_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.user_sessions
    ADD CONSTRAINT user_sessions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.user_tokens
    ADD CONSTRAINT user_tokens_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE public.billing_invoices ENABLE ROW LEVEL SECURITY;

CREATE POLICY billing_invoices_insert ON public.billing_invoices FOR INSERT WITH CHECK ((current_setting('app.principal_kind'::text, true) = 'staff'::text));

CREATE POLICY billing_invoices_select ON public.billing_invoices FOR SELECT USING (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((tenant_id)::text = ANY (string_to_array(COALESCE(current_setting('app.tenant_ids'::text, true), ''::text), ','::text)))));

CREATE POLICY billing_invoices_update ON public.billing_invoices FOR UPDATE USING ((current_setting('app.principal_kind'::text, true) = 'staff'::text)) WITH CHECK ((current_setting('app.principal_kind'::text, true) = 'staff'::text));

ALTER TABLE public.billing_plans ENABLE ROW LEVEL SECURITY;

CREATE POLICY billing_plans_select ON public.billing_plans FOR SELECT USING ((current_setting('app.principal_kind'::text, true) = ANY (ARRAY['staff'::text, 'client'::text])));

CREATE POLICY billing_plans_update ON public.billing_plans FOR UPDATE USING ((current_setting('app.principal_kind'::text, true) = 'staff'::text)) WITH CHECK ((current_setting('app.principal_kind'::text, true) = 'staff'::text));

ALTER TABLE public.messaging_inbox ENABLE ROW LEVEL SECURITY;

CREATE POLICY messaging_inbox_modify ON public.messaging_inbox USING (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((tenant_id)::text = current_setting('app.tenant_id'::text, true)))) WITH CHECK (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((current_setting('app.tenant_id'::text, true) <> ''::text) AND ((tenant_id)::text = current_setting('app.tenant_id'::text, true)))));

CREATE POLICY messaging_inbox_select ON public.messaging_inbox FOR SELECT USING (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((tenant_id)::text = ANY (string_to_array(COALESCE(current_setting('app.tenant_ids'::text, true), ''::text), ','::text)))));

ALTER TABLE public.messaging_outbox ENABLE ROW LEVEL SECURITY;

CREATE POLICY messaging_outbox_modify ON public.messaging_outbox USING (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((tenant_id)::text = current_setting('app.tenant_id'::text, true)))) WITH CHECK (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((current_setting('app.tenant_id'::text, true) <> ''::text) AND ((tenant_id)::text = current_setting('app.tenant_id'::text, true)))));

CREATE POLICY messaging_outbox_registration_insert ON public.messaging_outbox FOR INSERT WITH CHECK (((current_setting('app.principal_kind'::text, true) = 'registration'::text) AND (tenant_id IS NULL)));

CREATE POLICY messaging_outbox_select ON public.messaging_outbox FOR SELECT USING (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((tenant_id)::text = ANY (string_to_array(COALESCE(current_setting('app.tenant_ids'::text, true), ''::text), ','::text)))));

ALTER TABLE public.organization_invitations ENABLE ROW LEVEL SECURITY;

CREATE POLICY organization_invitations_registration_accept ON public.organization_invitations FOR UPDATE USING (((current_setting('app.principal_kind'::text, true) = 'registration'::text) AND (current_setting('app.invitation_hash'::text, true) <> ''::text) AND (token_hash = current_setting('app.invitation_hash'::text, true)) AND (accepted_at IS NULL))) WITH CHECK (((current_setting('app.principal_kind'::text, true) = 'registration'::text) AND (current_setting('app.invitation_hash'::text, true) <> ''::text) AND (token_hash = current_setting('app.invitation_hash'::text, true)) AND (accepted_at IS NOT NULL)));

CREATE POLICY organization_invitations_registration_select ON public.organization_invitations FOR SELECT USING (((current_setting('app.principal_kind'::text, true) = 'registration'::text) AND (current_setting('app.invitation_hash'::text, true) <> ''::text) AND (token_hash = current_setting('app.invitation_hash'::text, true))));

CREATE POLICY organization_invitations_staff ON public.organization_invitations USING ((current_setting('app.principal_kind'::text, true) = 'staff'::text)) WITH CHECK ((current_setting('app.principal_kind'::text, true) = 'staff'::text));

ALTER TABLE public.staff_alerts ENABLE ROW LEVEL SECURITY;

CREATE POLICY staff_alerts_staff ON public.staff_alerts USING ((current_setting('app.principal_kind'::text, true) = 'staff'::text)) WITH CHECK ((current_setting('app.principal_kind'::text, true) = 'staff'::text));

ALTER TABLE public.staff_audit_log ENABLE ROW LEVEL SECURITY;

CREATE POLICY staff_audit_log_insert ON public.staff_audit_log FOR INSERT WITH CHECK ((current_setting('app.principal_kind'::text, true) = 'staff'::text));

CREATE POLICY staff_audit_log_select ON public.staff_audit_log FOR SELECT USING ((current_setting('app.principal_kind'::text, true) = 'staff'::text));

ALTER TABLE public.tenant_invitations ENABLE ROW LEVEL SECURITY;

CREATE POLICY tenant_invitations_modify ON public.tenant_invitations USING (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((current_setting('app.tenant_id'::text, true) <> ''::text) AND ((tenant_id)::text = current_setting('app.tenant_id'::text, true)) AND ((tenant_id)::text = ANY (string_to_array(COALESCE(current_setting('app.tenant_ids'::text, true), ''::text), ','::text)))))) WITH CHECK (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((current_setting('app.tenant_id'::text, true) <> ''::text) AND ((tenant_id)::text = current_setting('app.tenant_id'::text, true)) AND ((tenant_id)::text = ANY (string_to_array(COALESCE(current_setting('app.tenant_ids'::text, true), ''::text), ','::text))))));

CREATE POLICY tenant_invitations_registration_accept ON public.tenant_invitations FOR UPDATE USING (((current_setting('app.principal_kind'::text, true) = 'registration'::text) AND (current_setting('app.invitation_hash'::text, true) <> ''::text) AND (token_hash = current_setting('app.invitation_hash'::text, true)) AND (accepted_at IS NULL))) WITH CHECK (((current_setting('app.principal_kind'::text, true) = 'registration'::text) AND (current_setting('app.invitation_hash'::text, true) <> ''::text) AND (token_hash = current_setting('app.invitation_hash'::text, true)) AND (accepted_at IS NOT NULL)));

CREATE POLICY tenant_invitations_registration_select ON public.tenant_invitations FOR SELECT USING (((current_setting('app.principal_kind'::text, true) = 'registration'::text) AND (current_setting('app.invitation_hash'::text, true) <> ''::text) AND (token_hash = current_setting('app.invitation_hash'::text, true))));

CREATE POLICY tenant_invitations_select ON public.tenant_invitations FOR SELECT USING (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((tenant_id)::text = ANY (string_to_array(COALESCE(current_setting('app.tenant_ids'::text, true), ''::text), ','::text)))));

ALTER TABLE public.tenant_memberships ENABLE ROW LEVEL SECURITY;

CREATE POLICY tenant_memberships_invitation_insert ON public.tenant_memberships FOR INSERT WITH CHECK (((current_setting('app.principal_kind'::text, true) = 'registration'::text) AND ((user_id)::text = current_setting('app.user_id'::text, true)) AND (EXISTS ( SELECT 1
   FROM public.tenant_invitations i
  WHERE ((i.tenant_id = tenant_memberships.tenant_id) AND (i.role = tenant_memberships.role) AND (current_setting('app.invitation_hash'::text, true) <> ''::text) AND (i.token_hash = current_setting('app.invitation_hash'::text, true)) AND (i.accepted_at IS NULL) AND (i.revoked_at IS NULL) AND (i.expires_at > now()))))));

CREATE POLICY tenant_memberships_modify ON public.tenant_memberships USING (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((tenant_id)::text = current_setting('app.tenant_id'::text, true)))) WITH CHECK (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((current_setting('app.tenant_id'::text, true) <> ''::text) AND ((tenant_id)::text = current_setting('app.tenant_id'::text, true)) AND ((tenant_id)::text = ANY (string_to_array(COALESCE(current_setting('app.tenant_ids'::text, true), ''::text), ','::text))))));

CREATE POLICY tenant_memberships_registration_insert ON public.tenant_memberships FOR INSERT WITH CHECK (((current_setting('app.principal_kind'::text, true) = 'registration'::text) AND (role = 'owner'::text) AND ((tenant_id)::text = current_setting('app.tenant_id'::text, true)) AND ((user_id)::text = current_setting('app.user_id'::text, true))));

CREATE POLICY tenant_memberships_select ON public.tenant_memberships FOR SELECT USING (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((tenant_id)::text = ANY (string_to_array(COALESCE(current_setting('app.tenant_ids'::text, true), ''::text), ','::text))) OR ((user_id)::text = current_setting('app.user_id'::text, true))));

ALTER TABLE public.tenant_modules ENABLE ROW LEVEL SECURITY;

CREATE POLICY tenant_modules_delete ON public.tenant_modules FOR DELETE USING ((current_setting('app.principal_kind'::text, true) = 'staff'::text));

CREATE POLICY tenant_modules_insert ON public.tenant_modules FOR INSERT WITH CHECK ((current_setting('app.principal_kind'::text, true) = 'staff'::text));

CREATE POLICY tenant_modules_select ON public.tenant_modules FOR SELECT USING (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((tenant_id)::text = ANY (string_to_array(COALESCE(current_setting('app.tenant_ids'::text, true), ''::text), ','::text)))));

ALTER TABLE public.tenant_payment_methods ENABLE ROW LEVEL SECURITY;

CREATE POLICY tenant_payment_methods_modify ON public.tenant_payment_methods USING (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((current_setting('app.tenant_id'::text, true) <> ''::text) AND ((tenant_id)::text = current_setting('app.tenant_id'::text, true)) AND ((tenant_id)::text = ANY (string_to_array(COALESCE(current_setting('app.tenant_ids'::text, true), ''::text), ','::text)))))) WITH CHECK (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((current_setting('app.tenant_id'::text, true) <> ''::text) AND ((tenant_id)::text = current_setting('app.tenant_id'::text, true)) AND ((tenant_id)::text = ANY (string_to_array(COALESCE(current_setting('app.tenant_ids'::text, true), ''::text), ','::text))))));

CREATE POLICY tenant_payment_methods_select ON public.tenant_payment_methods FOR SELECT USING (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((tenant_id)::text = ANY (string_to_array(COALESCE(current_setting('app.tenant_ids'::text, true), ''::text), ','::text)))));

ALTER TABLE public.tenant_subscriptions ENABLE ROW LEVEL SECURITY;

CREATE POLICY tenant_subscriptions_insert ON public.tenant_subscriptions FOR INSERT WITH CHECK ((current_setting('app.principal_kind'::text, true) = 'staff'::text));

CREATE POLICY tenant_subscriptions_select ON public.tenant_subscriptions FOR SELECT USING (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((tenant_id)::text = ANY (string_to_array(COALESCE(current_setting('app.tenant_ids'::text, true), ''::text), ','::text)))));

CREATE POLICY tenant_subscriptions_update ON public.tenant_subscriptions FOR UPDATE USING ((current_setting('app.principal_kind'::text, true) = 'staff'::text)) WITH CHECK ((current_setting('app.principal_kind'::text, true) = 'staff'::text));

ALTER TABLE public.tenants ENABLE ROW LEVEL SECURITY;

CREATE POLICY tenants_client_go_live ON public.tenants FOR UPDATE USING (((current_setting('app.principal_kind'::text, true) = 'client'::text) AND (lifecycle_status = 'onboarding'::text) AND ((id)::text = current_setting('app.tenant_id'::text, true)) AND ((id)::text = ANY (string_to_array(COALESCE(current_setting('app.tenant_ids'::text, true), ''::text), ','::text))))) WITH CHECK ((lifecycle_status = 'pending_approval'::text));

CREATE POLICY tenants_delete ON public.tenants FOR DELETE USING ((current_setting('app.principal_kind'::text, true) = 'staff'::text));

CREATE POLICY tenants_insert ON public.tenants FOR INSERT WITH CHECK ((current_setting('app.principal_kind'::text, true) = 'staff'::text));

CREATE POLICY tenants_registration_insert ON public.tenants FOR INSERT WITH CHECK (((current_setting('app.principal_kind'::text, true) = 'registration'::text) AND (lifecycle_status = 'pending_verification'::text) AND ((id)::text = current_setting('app.tenant_id'::text, true))));

CREATE POLICY tenants_registration_verify ON public.tenants FOR UPDATE USING (((current_setting('app.principal_kind'::text, true) = 'registration'::text) AND (lifecycle_status = 'pending_verification'::text) AND ((id)::text = current_setting('app.tenant_id'::text, true)))) WITH CHECK (((current_setting('app.principal_kind'::text, true) = 'registration'::text) AND (lifecycle_status = 'onboarding'::text)));

CREATE POLICY tenants_select ON public.tenants FOR SELECT USING (((current_setting('app.principal_kind'::text, true) = 'staff'::text) OR ((id)::text = ANY (string_to_array(COALESCE(current_setting('app.tenant_ids'::text, true), ''::text), ','::text)))));

CREATE POLICY tenants_update ON public.tenants FOR UPDATE USING ((current_setting('app.principal_kind'::text, true) = 'staff'::text)) WITH CHECK ((current_setting('app.principal_kind'::text, true) = 'staff'::text));

GRANT USAGE ON SCHEMA public TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.auth_events TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.billing_invoices TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.billing_plans TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.messaging_inbox TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.messaging_outbox TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.organization_invitations TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.staff_alerts TO connect_app;

GRANT SELECT,INSERT ON TABLE public.staff_audit_log TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.tenant_invitations TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.tenant_memberships TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.tenant_modules TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.tenant_payment_methods TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.tenant_subscriptions TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.tenants TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.user_credentials TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.user_sessions TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.user_tokens TO connect_app;

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.users TO connect_app;
