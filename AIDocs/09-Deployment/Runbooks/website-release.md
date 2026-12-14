# Website release: what the branch adds and how to repeat it in production

> Historical. This release ran on the former single Alembic line and `frontend/`, both removed
> on 14 Dec 2026. Its revisions below no longer exist; migrate today with `connect-migrate
> control-plane`, `platform`, then `fleet` (`database/README.md`).

Branch: `login-and-register-functionality`, cut from `master` after the marketing site and website concierge merged (PR 20649). Names of settings are listed here. Values are never written down. Keep them in `.env` locally and in Key Vault (secrets) or `deploy/config` (non-secret settings) in Azure.

## What the branch adds

1. **Colour and imagery.** The palette is now espresso and brick (`AIDocs/05-UI-UX/tokens/tokens.json`, generated into `frontend/packages/shared-ui/src/tokens.css`). A new token, `accent-fill`, is the button red on dark. The hero, footer and login panel use one recoloured still image. The two videos were removed. The logo and the four leadership photos were updated.
2. **Accounts.** `/register` (six fields), `/verify-email`, `/login`, `/forgot-password`, `/reset-password`, and a signed-in `/app`. They call the identity module of the API. The session is an HttpOnly cookie, so the web app and the API must share a registrable domain and `CONNECT_CORS_ORIGINS` must list the web origin. See `AIDocs/04-Modules/identity/README.md`. A staff "sign in with Microsoft" button appears when `VITE_ENTRA_TENANT_ID` and `VITE_ENTRA_CLIENT_ID` are set, but staff sign-in in the browser is not finished.
3. **Company page.** Photos on the team cards. Sarvesh Patel is Chief Operating Officer and Chief Information Officer.
4. **Contact email.** `sales@connectanswer.com` on the site, the footer, the mailto links, the chat knowledge, the error messages, and the voice assistant.
5. **"Have our AI assistant call you."** A home page section, `POST /api/v1/concierge/voice-call`, and `GET /api/v1/concierge/voice-call/consent`. A Vapi assistant rings the visitor.
6. **Leads table.** Every lead (contact form, chat callback, booked call, voice call) is saved in `concierge_leads` first, then the team is emailed.
7. **Microsoft 365 email.** `GraphEmailSender` sends through Microsoft Graph. SMTP stays as the fallback.

## Database

Two migrations, in order. Both create their tables in `public` explicitly.

| Revision | Table | Purpose |
| --- | --- | --- |
| `20261113_0002` | `concierge_voice_calls` | One row per call request: number, first name, consent version and time, hashed visitor address, status, Vapi call id |
| `20261113_0003` | `concierge_leads` | One row per lead: source, status (`new`, `contacted`, `qualified`, `closed`), contact fields, `notified_at` |
| `20261116_0004` | `messaging_outbox` (changed) | Adds `next_attempt_at` and `failed_at`, and lets `tenant_id` be empty for platform events. The worker now runs a handler per event and retries failures. |
| `20261116_0005` | `users`, `user_credentials`, `user_sessions`, `auth_events` | Client accounts and sign-in. Also lets a signed-in person read their own memberships. See `AIDocs/04-Modules/identity/README.md` |
| `20261116_0006` | `user_tokens`; new columns on `users` and `tenants` | Registration: one-time email tokens, accepted terms, tenant `code`, `organization_type`, `lifecycle_status`, and the sign-up path through row-level security. Existing tenants become `active` |
| `20261116_0007` | `tenant_profiles`, `tenant_branches`, `tenant_invitations`, `tenant_onboarding_skips` | Organization setup and user invitations, all under row-level security. See `AIDocs/04-Modules/tenants/README.md` |
| `20261116_0008` | `staff_audit_log`, `organization_invitations`; `tenants.approved_at` | Staff portal. The audit log is append-only. See `AIDocs/04-Modules/tenants/README.md` |

- Both tables hold website data, not tenant data. They have no tenant id and no row-level security.
- **Why `public` is named in the migration.** If the owner role is called `connect` and a schema called `connect` exists, an unqualified `CREATE TABLE` lands in the `connect` schema, where the application role does not look. This happened locally. Any future migration needs the same care.
- Run with the owner role: `uv run --directory backend alembic upgrade head`.
- The migrations grant `SELECT, INSERT, UPDATE` to `connect_app` only if that role exists when they run. If you create `connect_app` afterwards, run:
  `GRANT SELECT, INSERT, UPDATE ON TABLE public.concierge_voice_calls, public.concierge_leads TO connect_app;`
- Check: `select tablename from pg_tables where schemaname = 'public' and tablename like 'concierge%';` must list both tables.
- The running API must connect as a role that cannot bypass row-level security, never as the migration owner. In Azure the application and migration connection strings are separate Key Vault secrets read by separate workload identities (`deploy/README.md`).

## Settings

API service (names from `.env.example`):

| Setting | Notes |
| --- | --- |
| `CONNECT_ENV` | `prod` |
| `CONNECT_DATABASE_URL`, `CONNECT_DATABASE_MIGRATION_URL` | App role and owner role |
| `CONNECT_CORS_ORIGINS` | Must include the public website origin |
| `CONNECT_ANTHROPIC_API_KEY`, `CONNECT_CONCIERGE_MODEL` | Website chat guide |
| `CONNECT_CONCIERGE_LEADS_TO` | Where lead emails go: `sales@connectanswer.com` |
| `CONNECT_EMAIL_FROM` | The mailbox the Entra app is restricted to |
| `CONNECT_GRAPH_TENANT_ID`, `CONNECT_GRAPH_CLIENT_ID`, `CONNECT_GRAPH_CLIENT_SECRET` | Microsoft 365 app. Graph is used when these three and `CONNECT_EMAIL_FROM` are all set, otherwise SMTP |
| `CONNECT_VAPI_API_KEY` | Vapi private key |
| `CONNECT_VAPI_PHONE_NUMBER_ID` | The Vapi number that places calls |
| `CONNECT_VAPI_CONCIERGE_ASSISTANT_ID` | The website assistant. Unset it to switch the voice feature off |
| `CONNECT_VOICE_CALL_DAILY_CAP` | Default 50 |
| `CONNECT_VOICE_CALL_NUMBER_COOLDOWN_HOURS` | Default 12 |

Web build (read when the site is built, not at runtime):

| Setting | Notes |
| --- | --- |
| `VITE_API_BASE_URL` | Public URL of the API. Without it the page calls `localhost:8000` |
| `VITE_CONTACT_URL` | Optional scheduling link for "Book an intro call". Without it the button opens an email |
| `VITE_ENTRA_TENANT_ID`, `VITE_ENTRA_CLIENT_ID`, `VITE_ENTRA_API_SCOPE` | Staff sign-in on `/admin`. All three are needed. The scope is the API's exposed scope, for example `api://<api client id>/access` |
| `VITE_MARKETING_URL`, `VITE_MAIN_APP_URL`, `VITE_ADMIN_APP_URL` | Origins of the three web apps (for dev: `https://www.dev.connectanswer.com`, `https://app.dev.connectanswer.com`, `https://admin.dev.connectanswer.com`). Each app sends paths that belong to another app there, for example `/admin` on main-web goes to admin-web. Without them the links point at `localhost:4173`, `4174` and `4175` |

`CONNECT_SCOPE` and unprefixed `VAPI_*` names in a developer's `.env` are not read by the app.

## Staff sign-in (Entra)

An administrator does this once in Entra ID.

1. Register the API as an app. Expose a scope. Define the app roles `Staff`, `Staff.Admin`, `Staff.SuperAdmin`, `Staff.Support`, `Staff.Billing`.
2. Register the web app as a single-page application with the redirect address `https://<web address>/admin`. Give it permission to the API scope.
3. Assign roles to staff. Everyone gets `Staff`, plus one of the others. Without `Staff` the API refuses the token.
4. Set `CONNECT_ENTRA_TENANT_ID` and `CONNECT_ENTRA_AUDIENCE` on the API, and the three `VITE_ENTRA_*` values for the web build.
5. Require MFA for these accounts with a Conditional Access policy.
6. Check: sign in on `/admin`, approve a test organization with a reason, and find the entry on `/admin/audit`.

This flow has been tested with local staff sign-in only. It has not been run against a real Entra tenant.

## Vapi assistant

1. Put `CONNECT_VAPI_API_KEY` and `CONNECT_VAPI_PHONE_NUMBER_ID` in `.env`.
2. Run `uv run python scripts/vapi/create_concierge_assistant.py --write-env`. It creates "Connect Answer website assistant" and records its id in `.env`. For production, copy that id into the host's `CONNECT_VAPI_CONCIERGE_ASSISTANT_ID`.
3. After any change to `backend/src/connect/ai/prompts/concierge_knowledge.md` or `voice_concierge.py`, run the script again with no flag. It updates the existing assistant.
4. The script touches only this assistant. Other assistants in the same Vapi account belong to other products (CPAP patient outreach). Do not edit or reuse them.
5. The caller ID is the Vapi number. Decide whether that number also appears to other callers before launch.

## Microsoft 365 email (Graph)

An administrator does this once. The app has no mailbox password.

1. Create a shared mailbox to send from.
2. Entra ID, App registrations: a single-tenant app. Note the tenant id and client id.
3. Add the Microsoft Graph **application** permission `Mail.Send` and grant admin consent.
4. Create a client secret (24 months). Record its expiry. When it lapses, lead emails stop.
5. Restrict the app to the one mailbox with Exchange Online RBAC for Applications (`New-ServicePrincipal`, `New-ManagementScope`, `New-ManagementRoleAssignment -Role "Application Mail.Send"`). Verify with `Test-ServicePrincipalAuthorization`: allowed for the sending mailbox, denied for any other. Check the syntax against Microsoft's current RBAC for Applications page.
6. Put the four values in the API's settings.

Why not SMTP: Microsoft disables password SMTP by default at the end of December 2026.

## How the features behave

- **Voice call.** US numbers only. Toll-free and premium-rate numbers are refused. The visitor must tick the consent box, and the server accepts only the wording version it publishes. A call needs the Vapi settings above, otherwise the visitor sees the contact fallback. Limits: 2 requests per visitor address per 10 minutes (only for valid requests), one call per number per 12 hours, 50 calls per day. A failed call does not use up the number's allowance. The assistant says it is an AI first, says the call may be recorded, refuses patient information, and ends the call on "wrong number". Calls last at most five minutes. Recording is off.
- **Leads.** The lead is saved, then emailed. If only the email fails, the visitor still sees success and the row keeps an empty `notified_at`. Only if both fail does the visitor see an error.
- **Per-process limits.** The per-address limiter lives in memory. With more than one API instance each has its own count. The per-number and daily limits use the database and hold across instances.

## Before go-live

1. Migrations applied, both tables present in `public`, `connect_app` can read and write them.
2. All settings above set on the API. The web build has `VITE_API_BASE_URL`.
3. `/health/ready` is healthy.
4. `GET /api/v1/concierge/voice-call/consent` returns the wording.
5. Submit the contact form with a fake name. A row appears in `concierge_leads` with `notified_at` filled, and the email arrives at the leads address. Delete the test row.
6. Request a call to your own phone. It rings, the assistant says it is an AI, and a `concierge_voice_calls` row and a `voice_call` lead exist.
7. Open `/login`, `/register`, `/company` and the home page on a phone.
8. Have counsel read the consent wording.

## Rollback

- Voice only: unset `CONNECT_VAPI_CONCIERGE_ASSISTANT_ID`. The page then shows the contact fallback.
- Email only: unset the `CONNECT_GRAPH_*` values to fall back to SMTP.
- Database: `alembic downgrade 20261112_0001` drops both tables and their rows. Export them first.

## Not built yet

- Organization setup after sign-in, the staff portal, and Terms of Service and Privacy Policy pages (`AIDocs/02-Requirements/FunctionalRequirements/accounts-and-admin-build-plan.md`).
- A do-not-call list. Today "stop" is handled only during a call.
- Vapi end-of-call reports (summary, transcript, outcome). They need the API on a public address.
- A staff screen for leads, and a retention rule for phone numbers and lead text.
- A Vapi HIPAA arrangement, if callers might discuss patients.
- The Playwright tests have not been run against the new header and pages.
