# ADR-002: Accounts, sign-in, and tenant isolation

## Status

Accepted on 2026-11-16.

## Context

Connect Answer needs registration, sign-in, a staff admin area, and a tenant admin area. It serves medical and non-medical organizations. An earlier proposal used one central platform database plus one database per tenant, with separate password stores for platform administrators and tenant users.

The repository already isolates tenants with PostgreSQL row-level security in one database (ADR-001), signs staff in with Microsoft Entra ID, and keeps a tenant registry in `tenants` and `tenant_memberships`.

A tenant is an organization. A user is a person. One person may belong to several tenants.

## Decisions

1. **One database with row-level security.** Tenant-owned tables carry `tenant_id` and force row-level security. The API, worker, and scheduler connect as `connect_app`, which cannot bypass it. There is no database per tenant and no provisioning job. A dedicated database for one enterprise customer stays possible later, because all access goes through one session factory.
2. **Staff sign in with Entra ID only.** There is no staff password table. MFA is enforced by Entra. Platform roles are Entra app roles: `Staff.SuperAdmin`, `Staff.Admin`, `Staff.Support`, `Staff.Billing`. Routes check a permission, never a role name, and one mapping in code says which role holds which permission.
3. **Clients have accounts in our database.** One global `users` table, with `tenant_memberships` giving each user a role in each tenant. Passwords are hashed with argon2id. Verification, reset, and invitation tokens are stored hashed, expire, and work once.
4. **Client sessions are server-side.** The browser holds an HttpOnly, Secure, SameSite cookie. The database holds the hashed session id, so a session can be revoked. Every state-changing request is checked against cross-site forgery.
5. **Registration is public. Going live is not.** Anyone can register and verify an email, then set up the organization. Staff approve a tenant before it is active. A medical tenant also needs its compliance section complete.
6. **Two tenant roles in the first release:** Tenant Administrator and Member, checked against a permission catalog in code. Branch-scoped and custom roles come later.
7. **Patients are not accounts** in this work.
8. **Secrets never enter the outbox.** An event that leads to an email with a link names the user, not the token. The worker's handler creates the token and sends the email in one step.

## What was kept from the earlier proposal

Separate identity boundaries for staff and tenant users. Hashed, expiring, single-use tokens. MFA for administrators. Audited staff actions. Tenant context checked on every request. A six-field registration form, with onboarding as a separate, resumable flow.

## What was not kept, and why

| Proposal | Decision | Reason |
| --- | --- | --- |
| `platform_db` plus one `tenant_db` per tenant | One database, row-level security | Each extra database adds a migration run, a connection pool, a secret, and a failure mode. Isolation is already enforced by the database role. |
| `platform_user`, `platform_role`, `platform_permission` tables | Entra app roles | Disabling a Microsoft account removes staff access. No first-administrator account has to be seeded. |
| Users stored per tenant | Global `users` plus memberships | One person can belong to several organizations with one sign-in. |
| `tenant.status_cd` of `I` or `A` | `lifecycle_status` with six values | The tenant passes through verification, onboarding, approval, and suspension. |
| `tenant.admin_email`, `admin_phone` | Columns on the user | Administrators change, and a tenant can have several. |
| `tenant_id BIGINT` | The existing UUID | Already in use, and safe to show in a URL. |
| Infrastructure admin screens | Not built | Render and Azure already provide them. |

## Consequences

- Sign-up and sign-in run before a principal exists. Row-level security gains a narrow path for them (build plan, step 2).
- The web app and the API must share a registrable domain, or the session cookie is not sent.
- Account emails need a connectanswer.com mailbox.
- Adding a staff member is done in Entra by an administrator, not in `/admin`.
