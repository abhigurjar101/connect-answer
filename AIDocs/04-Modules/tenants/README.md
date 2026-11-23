# tenants

## Purpose

The tenant registry, who belongs to each tenant, and the setup a tenant completes after registering. A tenant is an organization. Decisions are in `AIDocs/03-Architecture/ArchitectureDecisionRecords/ADR-002-accounts-and-tenancy.md`.

## Use cases

Staff routes, from the first release: `GET/POST /api/v1/tenants`, `GET /api/v1/tenants/{id}`, `POST /api/v1/tenants/{id}/memberships`.

Setup routes, for the tenant's own people. All sit under `/api/v1/tenants/{tenant_id}`:

| Route | Who | What it does |
| --- | --- | --- |
| `GET /onboarding` | Any member | The checklist, progress, and whether go-live can be requested |
| `POST /onboarding/sections/{key}/skip` | Administrator | Skip an optional section |
| `POST /go-live-request` | Administrator | Send the tenant to staff for approval |
| `GET /profile`, `PUT /profile` | Member reads, administrator writes | Legal name, Tax ID, NPI, address, go-live date |
| `GET/POST /branches`, `PUT/DELETE /branches/{id}` | Member reads, administrator writes | Offices and facilities |
| `GET /people` | Administrator | Members and open invitations |
| `POST /invitations`, `POST /invitations/{id}/resend`, `DELETE /invitations/{id}` | Administrator | Invite, resend, revoke |
| `PUT /members/{user_id}`, `DELETE /members/{user_id}` | Administrator | Change a role, remove a member |

`GET /api/v1/tenants/organization-types` is public and feeds the registration form.

## How access is decided

1. The tenant comes from the path. `get_setup_handlers` checks it is in the caller's own tenant list, which is read from the database on every request.
2. That tenant becomes the active tenant for row-level security, so a person in several tenants always works in the one the address names.
3. The caller's role in that tenant is loaded. Reading needs any membership. Changing needs an administrator: the `owner` or an `admin`.
4. Row-level security checks the tenant again on every table.

Staff pass every check. The staff portal below reads a tenant's setup through these same use cases.

## Onboarding

The checklist is built from the organization type and from the data, never from a flag someone ticks.

| Section | Completed when | Required |
| --- | --- | --- |
| Organization Profile | Legal name, Tax ID, and a full address are saved | Always |
| Branches & Locations | At least one branch exists | Medical types. A business may skip it |
| Users & Permissions | A second member exists or an invitation was sent | No. May be skipped |
| Branding & Domain, Communication Setup | Shown as "with our team". Not counted | No |
| Integrations & Compliance | Medical types only. Shown as "with our team". Not counted | No |

The profile saves as a draft: any field may be empty, and a filled field must be valid. The Tax ID is an EIN of nine digits. The NPI is ten digits with a valid check digit. Progress is the share of counted sections that are completed or skipped.

Go-live can be requested when every required section is completed and the tenant is in `onboarding`. It moves the tenant to `pending_approval` and queues `tenant.go_live_requested`. It activates nothing. Staff approve in the staff portal.

## People and invitations

Roles are `owner`, `admin`, and `member`. The owner is whoever registered. Screens call the owner and admins "Tenant Administrator".

- An invitation names an email address and a role of `admin` or `member`. Nobody is invited as owner.
- One open invitation per address in a tenant. Fifty open invitations at most.
- The API queues `tenant.invitation_requested` with the invitation id. The worker creates the token and sends the email. The token is 256 random bits, stored as a SHA-256 hash, valid for seven days, and works once. Resending replaces the token, so the earlier link stops working.
- The owner cannot be changed or removed. A tenant always keeps at least one administrator.
- Removing a member ends their access on their next request.

Accepting happens in the identity module, because the person may need an account: `POST /api/v1/auth/invitations/preview` and `/accept`. See `AIDocs/04-Modules/identity/README.md`.

## Staff portal

Routes under `/api/v1/admin`. Staff sign in with Microsoft Entra ID. A client session is refused with 403.

| Route | Permission | What it does |
| --- | --- | --- |
| `GET /admin/me` | Any staff role | The signed-in person's roles and permissions |
| `GET /admin/tenants` | `tenants.read` | List, filter by status, search by name or code, with a count per status |
| `GET /admin/tenants/{id}` | `tenants.read` | Tenant, setup checklist, profile, branches, people, and its history |
| `POST /admin/tenants/{id}/actions` | Depends on the action | Approve, return for changes, suspend, reactivate, archive |
| `GET /admin/audit` | `audit.read` | The audit log, newest first |
| `GET/POST /admin/organization-invitations`, `/{id}/resend`, `/{id}/revoke` | `tenants.read` to list, `tenants.invite` to change | Invite someone to register an organization |

**Roles.** Staff roles are Entra app roles, assigned in Entra. `platform/security/permissions.py` is the only place that maps a role to permissions.

| Role | Permissions |
| --- | --- |
| `Staff`, `Staff.Support`, `Staff.Billing` | `tenants.read` |
| `Staff.Admin` | read, approve, suspend, invite, `audit.read` |
| `Staff.SuperAdmin` | everything, including `tenants.archive` |

Every staff token must carry `Staff`. A role the mapping does not know grants nothing.

**Actions.** Each needs a reason of at least a few words.

| Action | From | To | Email to the tenant's administrators |
| --- | --- | --- | --- |
| Approve | `pending_approval` | `active` | Approved |
| Return for changes | `pending_approval` | `onboarding` | Includes the reason, so it is written for the customer |
| Suspend | `onboarding`, `pending_approval`, `active` | `suspended` | Suspended. The reason is not included |
| Reactivate | `suspended` | `active` if it was approved before, otherwise `onboarding` | Restored |
| Archive | Any state but `archived` | `archived` | None |

Reactivating never skips approval. Archiving cannot be undone from the portal.

**What suspension does.** A suspended or archived tenant stays in its people's tenant list, so the web app can say why it is closed. It is left out of the principal, so every tenant route answers 403 from the next request. Sessions are not ended, because a person may belong to other tenants.

**Audit log.** `staff_audit_log` records who, what, when, and why for every action above and for each invitation sent or revoked. The entry is written in the same transaction as the change. The application role can read and insert rows. It has no update or delete privilege and no policy for either, and row-level security is forced, so even the table owner cannot delete a row without first changing the table. A retention rule, when one is wanted, has to be a deliberate migration.

**Inviting an organization.** Staff enter an email, an organization name, and a type. The worker emails a link to `/register#invite=...` that lasts 14 days and works once. The form opens filled in, with the email fixed. Registering through it creates a verified account and a tenant already in `onboarding`, because the link proves the address. An address that already has an account cannot be invited.

## Module access

Staff choose which product modules each tenant has, at `/admin/modules`.

- The catalog is in `domain/modules.py`: brain, employees, contacts, calls, outreach, intake, workqueue, workflows, plans, billing. A module is code, so the list changes with a release.
- `tenant_modules` holds one row per tenant and module the tenant has. No row means the tenant does not have it. A new tenant has none.
- `PUT /admin/tenants/{id}/modules/{key}` turns one on or off. It needs the `modules.manage` permission (Admin and Super admin) and a reason, and writes `module.enable` or `module.disable` to the audit log in the same transaction. An archived tenant cannot be changed.
- `GET /admin/module-access` is the paged table staff see. `GET /tenants/{id}/modules` tells a tenant's own people what they have.
- A module's routes call `require_module` from `connect.platform.security.policies` with a `ModuleAccess` (`SqlModuleStore` implements it). No product module has routes yet, so nothing calls it today. Each module adds the call when it is built.

## Notifications

Staff see what is broken or overdue at `/admin/notifications`. The code is in `connect.platform.alerts`, because the checks span the outbox, tenants, and sign-in.

- The scheduler job `check-alerts` runs every five minutes (`hosts/scheduler/alerts.py`). Each check returns a finding for each thing that is wrong now.
- An alert opens when a finding first appears, is refreshed while it keeps appearing, and resolves itself when it stops. `staff_alerts` allows one open alert per rule and subject.
- Staff with `alerts.manage` (Admin and Super admin) can acknowledge an open alert. That records who is on it. It does not close it. Every staff role has `alerts.read`.
- Alerts are shown in the portal only. No email is sent for one.
- An alert's text never includes an outbox payload, an email address, or a network address.

| Rule | Severity | Opens when |
| --- | --- | --- |
| `delivery.failed` | critical | The worker gave up on an outbox message after its last retry. |
| `delivery.stalled` | critical | A queued message has not been tried for 15 minutes, so the worker is down or stuck. |
| `database.unprotected` | critical | A table with a `tenant_id` column lacks forced row-level security, or the application role can bypass it. |
| `approval.waiting` | warning | An organization asked to go live more than 48 hours ago and still waits. |
| `signin.repeated_failures` | warning | One account has 10, or one address has 20, failed sign-ins in an hour. |
| `invitation.expired` | info | An invitation to register expired unused and was not revoked. |

To add a rule: add it to `RULES` in `platform/alerts/alerts.py`, write a check that returns findings, and call it from `collect_findings`.

## Roles and permissions

`/admin/roles` shows staff what each role may do and who holds which role. It is read only.

- Staff roles and their permissions come from `connect.platform.security.permissions`. `PERMISSION_LABELS` and `ROLE_LABELS` hold the wording. Staff roles are assigned in Entra, so the portal cannot list staff.
- Tenant roles come from `domain/roles.py`. That table describes what `Actor.require_member` and `Actor.require_administrator` enforce; a test keeps the two in step. Change both together.
- `GET /admin/roles` returns both tables. `GET /admin/members` is a paged list of every membership with the person, the organization, and the role. Both need `tenants.read`.

## Tenant data

`tenants`, `tenant_memberships`, `tenant_profiles`, `tenant_branches`, `tenant_invitations`, and `tenant_onboarding_skips` are tenant-owned and force row-level security. A client reads rows in its own tenants and writes rows in the active tenant.

Two narrow paths exist for people who are not signed in. Both use the `registration` session kind:

- **Sign-up** (migration `20261116_0006`): create one tenant that is pending verification, with its creator as owner.
- **Accepting an invitation** (migration `20261116_0007`): read and close the one invitation whose token hash is presented, and add the membership it names. The database checks the tenant, the role, the person, and that the invitation is still open. A token for a member invitation cannot create an administrator, and cannot reach another tenant.

A client may also move its own tenant from `onboarding` to `pending_approval`. The database refuses any other status change by a client.

The Tax ID and NPI are business identifiers, not patient information. No patient data belongs in this module.

## Events

`tenant.created`, `tenant.membership_added`, `tenant.invitation_requested`, `tenant.go_live_requested`, `platform.organization_invitation_requested`. Status-change notices go out as `platform.email_requested`.

## Web pages

In `ui/apps/main-web/src/features/workspace`: `/app` (setup checklist), `/app/profile`, `/app/branches`, `/app/users`. `/accept-invite` is in `features/auth`.

In `ui/apps/admin-web/src/features/admin`: `/admin` (tenants), `/admin/tenants/{id}`, `/admin/notifications`, `/admin/modules`, `/admin/billing`, `/admin/invitations`, `/admin/roles`, `/admin/audit`. Every list uses `EnterpriseDataGrid` from `@connect/data-grid`, which pages and sorts; the server pages the tenant, module access, invitation, and audit lists. `app/staffAuth.tsx` holds staff sign-in: Microsoft sign-in with PKCE when `VITE_ENTRA_TENANT_ID`, `VITE_ENTRA_CLIENT_ID`, and `VITE_ENTRA_API_SCOPE` are set, and a local sign-in on a developer's machine otherwise.

## Not built yet

- A staff role with time-limited access to work inside a tenant.
- Editing what a role may do, and roles a tenant defines for itself.
- Email or chat delivery of alerts, payment and trial alerts, and removing old resolved alerts.
- Branch-scoped and custom roles, and handing ownership to another person.
- Branding, communication setup, and integrations.
- A limit on how often one invitation can be resent.
