# Database architecture

Tenant-owned tables enable and force row-level security.

- `app.principal_kind` is `staff`, `client`, or `registration`.
- `app.tenant_ids` is the caller's tenant list.
- `app.tenant_id` is the active tenant for a write.
- `app.user_id` is the signed-in person. It is set only while their memberships are looked up.
- `app.invitation_hash` is the hash of an invitation token. It is set only while that invitation is previewed or accepted.

Staff can read and write registry rows. A client reads rows for tenants in `app.tenant_ids`. A client write must name the active tenant. An empty active tenant fails the write check.

A person can read their own rows in `tenant_memberships` through `app.user_id`. Sign-in uses this to learn the person's tenants. It allows no write and shows no tenant row.

`registration` is not a signed-in caller. Sign-up, email verification, and password reset set it before anyone is signed in. It can insert one tenant whose status is `pending_verification` and whose id is `app.tenant_id`, insert the owner membership for `app.user_id` in that tenant, move that tenant to `onboarding`, and insert an outbox row with no tenant. It can read no tenant and no one else's membership.

With `app.invitation_hash` set, `registration` can also read and close that one invitation and insert the membership it names: the same tenant, the same role, for `app.user_id`, while the invitation is open.

A client can move its own tenant from `onboarding` to `pending_approval`. No other status change by a client passes.

`tenant_profiles`, `tenant_branches`, `tenant_invitations`, and `tenant_onboarding_skips` follow the standard tenant rules.

`staff_audit_log` is staff-only and append-only: staff can select and insert, nobody can update or delete through the application role. `organization_invitations` is staff-only, except that `registration` with `app.invitation_hash` can read and close that one invitation. `tenant_modules` (which tenant has which module) can be read by staff and by the tenant's own people; only staff can insert or delete. `staff_alerts` is staff-only; the application role can select, insert, and update, not delete. `billing_plans` can be read by anyone signed in and updated by staff. `tenant_subscriptions` and `billing_invoices` can be read by the tenant's own people and written only by staff and the scheduler. `tenant_payment_methods` follows the standard tenant pair; it holds FluidPay's ids and the last four digits, never a card number.

`tenants` carries `approved_at`, `code`, `organization_type`, and `lifecycle_status` (`pending_verification`, `onboarding`, `pending_approval`, `active`, `suspended`, `archived`).

The outbox and inbox use the same rules. The worker sets the staff kind for relay and purge. An outbox row with no tenant is a platform event, and only the staff kind sees it.

Account tables (`users`, `user_credentials`, `user_sessions`, `user_tokens`, `auth_events`) hold no tenant data and have no row-level security. Only the identity module reads them.
