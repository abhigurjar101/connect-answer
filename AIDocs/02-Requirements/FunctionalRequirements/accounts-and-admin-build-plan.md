# Accounts and admin: build plan

Decisions are in `AIDocs/03-Architecture/ArchitectureDecisionRecords/ADR-002-accounts-and-tenancy.md`. This file says what is built, in what order, and when each step is done.

## The flow

1. `/register` takes six fields: organization name, organization type, administrator full name, business email, contact phone, password. The visitor accepts the terms, and the accepted version is recorded.
2. One transaction creates the tenant (UUID, tenant code, slug, status `pending_verification`), the user, and the owner membership.
3. The user verifies the email address, signs in at `/login`, and lands on `/app/onboarding`.
4. Onboarding is a list of sections with saved drafts and a progress bar. The server builds the list from the organization type.
5. The administrator requests go-live. Staff approve in `/admin`. The tenant becomes `active`.

Organization types: Hospital, Clinic, Healthcare Group, Private Practice, DME Provider, Other healthcare, Business. Every type except Business sets `healthcare_enabled`.

Tenant lifecycle: `pending_verification`, `onboarding`, `pending_approval`, `active`, `suspended`, `archived`.

## Tables

| Table | Owner | Row-level security |
| --- | --- | --- |
| `users`, `user_credentials`, `user_sessions`, `user_tokens`, `auth_events` | `identity` module | Not tenant data. Reached only through the identity module. |
| `tenants` (new columns `code`, `organization_type`, `lifecycle_status`) | `tenants` module | Yes, existing |
| `tenant_profiles`, `tenant_branches`, `tenant_invitations`, `tenant_onboarding_sections` | `tenants` module | Yes |
| `staff_audit_log` | `tenants` module | Staff only |

## Steps

Each step is one pull request and passes `ruff`, `pyright`, `lint-imports`, `pytest`, and the OpenAPI export.

| Step | Scope | Done when |
| --- | --- | --- |
| 1. Groundwork (built) | The API, worker, and scheduler connect as `connect_app` on Render. The worker runs a handler for each outbox event and retries a failure. Outbox rows may have no tenant. The pipeline runs on `master`. | A queued email is delivered by the worker. |
| 2. Identity (built) | Migration and `modules/identity`. Sign-in, sign-out, `/me`, sessions, throttling. `get_principal` accepts a session cookie. Row-level security gains `app.user_id`. | A verified user signs in. Cross-tenant reads fail in the isolation tests. |
| 3. Registration (built) | Sign-up, verify email, resend, forgot and reset password. Tenant lifecycle columns. Row-level security gains a `registration` kind. Cleanup of unverified sign-ups in the scheduler. | Sign-up creates tenant, user, and owner in one transaction. A duplicate email gives the same response as a new one. |
| 4. Web (built) | `features/auth/api.ts`, an auth provider, route guards, `/verify-email`, `/forgot-password`, `/reset-password`. The register form takes the six fields. | The flow works end to end in the preview build. |
| 5. Onboarding (built) | `/app/onboarding`, organization profile, branches, user invitations, `/accept-invite`, request go-live. | An invited user joins only the inviting tenant. The last administrator cannot be removed. |
| 6. Staff portal (built) | Microsoft sign-in in the browser. `/admin/tenants`, tenant detail, approve, suspend, reactivate, archive. Invite an organization. Audit log. | Staff approve a tenant and the audit log records who, what, when, and why. |
| 7. Staff portal redesign (in progress) | Sidebar shell and a paged, sortable data table on every list (built). Module access per tenant, audited (built). Notifications from scheduled checks (built). Roles and permissions, read only (built). Billing with FluidPay: plans, subscriptions, card on file, hourly charge run, invoices (built; not yet run against a FluidPay sandbox). | Staff turn a module on for a tenant and the audit log records it. |
| 8. Later | Billing in `plans`. AI employee limits in `employees`. Single sign-on. Authenticator-app MFA for tenant administrators. Custom and branch-scoped roles. Time-limited support access. Branding, communication setup, integrations. | Not in this branch. |

## Step 1 detail

- **Database role.** `render.yaml` no longer copies the owner connection string into `CONNECT_DATABASE_URL`. That value is set by hand to the `connect_app` connection string. The owner string stays in `CONNECT_DATABASE_MIGRATION_URL` on the API only.
- **Outbox delivery.** `relay_once` takes a map of event type to handler. Each row runs in a savepoint. A failure rolls back that row's work, raises its attempt count, and schedules a retry with a growing delay. After `CONNECT_OUTBOX_MAX_ATTEMPTS` the row is marked failed and left for inspection. A row with no handler is marked published, as before. Delivery is at least once.
- **Email event.** `platform.email_requested` carries a recipient, subject, and plain text body. It is for notices only. A message with a sign-in link, reset link, or invitation link is never queued this way (ADR-002, decision 8).
- **Outbox rows without a tenant.** `messaging_outbox.tenant_id` may be null for platform events. Only the staff kind can read or write such a row.
- **Pipeline.** The code lives on `master`. `main` holds one README commit. Triggers and the shipped-migration check now use `master`. In Azure Repos a pull request build is set by a branch policy on `master`, not by the `pr:` block in the YAML.

## Needed before production

- FluidPay: run the card form and a charge against the sandbox, then set the production keys and `CONNECT_FLUIDPAY_BASE_URL` on Render. Set the real plan names and prices in `/admin/billing`.

- Domain names for the web app and the API under one registrable domain.
- A connectanswer.com mailbox for account emails, with the Entra mail app allowed to send from it.
- The Entra app roles in ADR-002, assigned to staff, and the staff web settings `VITE_ENTRA_TENANT_ID`, `VITE_ENTRA_CLIENT_ID`, `VITE_ENTRA_API_SCOPE`. Microsoft sign-in in the browser has not been run against a real Entra tenant yet.
- A step that runs `alembic upgrade head` on deploy. The image does not run it today.
- `CONNECT_WEB_BASE_URL` on the worker, set to the public web address. Email links use it.
- Real Terms of Service and Privacy Policy pages. The form records the accepted version, but there is nothing to read yet. Have counsel review them.
