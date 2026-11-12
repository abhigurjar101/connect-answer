# Database architecture

Tenant-owned tables enable and force row-level security.

- `app.principal_kind` is `staff` or `client`.
- `app.tenant_ids` is the caller's tenant list.
- `app.tenant_id` is the active tenant for a write.

Staff can read and write registry rows. A client reads rows for tenants in `app.tenant_ids`. A client write must name the active tenant. An empty active tenant fails the write check.

The outbox and inbox use the same rules. The worker sets the staff kind for relay and purge.
