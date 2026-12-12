# 05 — Data model and schema

**Status: Decided** for Python + PostgreSQL blueprint (2026-11-17).  
Rules: [01](./01-platform-architecture.md). RBAC tables: [09](./09-security-and-rbac.md).  
Postgres replaces SQL Server; semantics follow the common foundation entities, adapted.

---

## 1. Databases

| Database | Contents |
|---|---|
| **Control plane** | `tenant_registry`, `tenant_host` (routing only) |
| **Platform** | Schema version, durable scheduler tables |
| **Tenant** (one per tenant) | All security, config, operational, and module tables |

Connection strings for tenants come from registry **references** (secret store), never plaintext passwords in the registry row.

---

## 2. Conventions (PostgreSQL)

| Topic | Rule |
|---|---|
| Names | `snake_case` tables and columns |
| Primary key | `id UUID PRIMARY KEY` (UUIDv7 from app) |
| Time | `TIMESTAMPTZ` UTC |
| Soft delete | `is_deleted BOOLEAN NOT NULL DEFAULT FALSE` opt-in |
| Concurrency | `concurrency_token TEXT/VARCHAR NOT NULL`; update compares token → 409 |
| Booleans | `BOOLEAN` |
| Small enums | `SMALLINT` + CHECK (access_level, kind) |
| Unique natural keys | UNIQUE constraints; soft-delete reuse → **partial unique index** `WHERE NOT is_deleted` |
| Migrations | Alembic; Tenant vs Platform revision chains |
| ORM | SQLAlchemy mappings mirror DDL; ORM does not invent prod schema |

### High-volume tables

PostgreSQL does not keep a clustered index. UUIDv7 insert order is already time-ordered, so these tables do **not** add a blanket `seq` column.

**Must partition by month** (declarative `RANGE`) on `created_at` — `occurred_at` for `audit_entry`: `audit_entry`, `outbox_message`, `inbox_message`, `notification_item`, `webhook_delivery`, `user_session`. Retention is implemented as partition `DETACH` then `DROP`, **not** a mass `DELETE`. The primary key is `(id, <time column>)` because Postgres requires the partition key in every unique index. Add a BRIN index on the time column.

**`seq BIGINT GENERATED ALWAYS AS IDENTITY`** only on `outbox_message` (dispatch cursor) and `change_set` (history/CDC cursor) — the two places a strict monotonic order is genuinely needed. It is unique, never the primary key, and never returned by an API.

Other append tables (`field_change`, `communication_delivery`, `webhook_inbox`, `report_*` jobs, `document_ai_job`, `idempotency_record`, `workflow_instance`) keep UUID `id` plus BRIN on time. Revisit partitioning when a table’s purge is a mass delete.

---

## 3. Entity contract mapping

| Contract | Columns |
|---|---|
| Administered record | `created_by`, `created_at`, `modified_by`, `modified_at`, `concurrency_token` |
| State/job | `created_at`, `concurrency_token`, optional `modified_at` |
| Append-only fact | `occurred_at` or `created_at` (± `created_by`); no concurrency token |
| Protocol | purpose-specific timestamps (outbox/inbox/…) |
| Soft delete | `is_deleted` |

Protocol tables are outside audit actor contracts.

---

## 4. Control-plane tables

### `tenant_registry`

`id`, `key` (immutable unique), `display_name`, `status` (see [16](./16-tenant-lifecycle-and-control-plane.md)), `cluster_id`, `region`, `schema_version`, `migration_state`, `last_migration_at`, `database_reference` (secret indirection, never a password), `primary_host` optional, `created_at`, `updated_at`, `concurrency_token`.

### `tenant_host`

Normalized host → tenant; unique host.

---

## 5. Tenant — identity principals

| Table | Notes |
|---|---|
| `app_user` | username/email unique per tenant; password hash; security stamp; active; lockout fields; email_confirmed; audit+concurrency |
| `role` | immutable `code`; is_system; active; audit+concurrency |
| `user_role` | unique `(user_id, role_id)` |
| `external_login` | provider + subject; no tokens |
| `user_session` | metadata + revoke; high-volume shape |

**Do not store:** plaintext password, OTP, refresh/access tokens, patient ids.

---

## 6. Tenant — RBAC catalog (Decided)

Replace legacy binary `permission` definition table with:

| Table | Role |
|---|---|
| `auth_feature` | RBAC area; `code`, `module`, `is_enabled`, `is_active`, audit+concurrency |
| `auth_functionality` | Child of feature via `auth_feature_id`; `code`, `kind`, `short_code`, `is_active` |
| `role_permission` | `(role_id, auth_functionality_id, access_level)` unique pair |
| `user_permission` | `(user_id, auth_functionality_id, access_level)` unique pair |

`access_level`: 0 Deny, 1 Read, 2 Write.  
Full DDL semantics: [09](./09-security-and-rbac.md) and [authorization-schema.md](../Features/Identity/authorization-schema.md).

Feature flags remain `feature_definition` / `feature_value` — **not** RBAC.

---

## 7. Tenant — configuration

| Tables | Notes |
|---|---|
| `setting_definition` / `setting_value` | Secret flag; protector; concurrency on values |
| `feature_definition` / `feature_value` | Flags |
| `type_ref` / `status_ref` | Namespaced codes; deactivate in use |

---

## 8. Tenant — operational

| Table | Purpose |
|---|---|
| `outbox_message` | Reliable publish |
| `inbox_message` | Dedup |
| `idempotency_record` | Explicit idempotency |
| `audit_entry` | Action audit |
| `change_set` / `field_change` | Optional field history |
| `change_history_stage` | Retention staging |
| `workflow_instance` | Leased workflow |
| `dead_letter` / equivalent | After max attempts |

Payloads: ids/codes only; payload guard on write.

---

## 9. Tenant — MFA / lifecycle support

| Table | Purpose |
|---|---|
| Authenticator / WebAuthn credential tables | Secrets stored hashed/encrypted per MFA design; never log |
| (No raw reset-token column) | Stamp-bound tokens or nonce hash only |

---

## 10. Module-owned tables (catalogue)

Implement with the ModuleData pattern when the module loads. **Columns, types, and constraints for every table below are in [05a](./05a-module-table-contracts.md)** — that page is the source, and a fresh repository never reads a `db/Tenant` SSDT folder or any other .NET artefact to build its schema.

| Module | Tables |
|---|---|
| Communication | `communication_delivery`, `communication_template`, `communication_suppression` |
| Notifications | `notification_item`, `notification_preference` |
| Documents | `document_item`, `document_grant`, `document_ai_job` |
| Reporting | `report_definition_setting`, `report_custom_definition`, `report_definition_version`, `report_definition_grant`, `report_execution`, `report_export_job`, `report_export_schedule`, `report_subscription`, `report_delivery`, `report_dashboard`, `report_dashboard_widget` |
| Approvals | `approval_request` |
| Entitlements | `tenant_entitlement` |
| Webhooks | `webhook_endpoint`, `webhook_delivery`, `webhook_inbox` |
| Privacy | `legal_hold` (+ DSAR process tables as designed) |
| Localization | `user_display_preference` |
| Integration registry | `tenant_integration` (+ provider catalog as designed) |
| Users UX | `user_grid_view` (soft delete) |
| Metering (Should) | `usage_event`, `usage_rollup` |
| Sample | sample note / demo tables |

Translation reference, for the rare case someone reads a historical SQL Server script as evidence. It is a reading aid, not a build step:

| SQL Server | PostgreSQL |
|---|---|
| `UNIQUEIDENTIFIER` | `UUID` |
| `NVARCHAR(n)` | `VARCHAR(n)` or `TEXT` |
| `DATETIMEOFFSET` | `TIMESTAMPTZ` |
| `BIT` | `BOOLEAN` |
| `TINYINT` | `SMALLINT` |
| `VARBINARY` | `BYTEA` |
| `IDENTITY` | `GENERATED ALWAYS AS IDENTITY` (not `BIGSERIAL`) — and only where §2 allows a `seq` |

---

## 11. Platform DB

The scheduler is **platform-owned on Postgres** ([02 §2.4](./02-tech-stack-python-postgres-react.md)); no third-party library owns this schema.

| Table | Role |
|---|---|
| `platform_schema_version` | Alembic version for the Platform database |
| `job_definition` | Module-declared job code → handler key; sync refuses unknown handlers |
| `job_trigger` | One-shot `run_at` or recurring `cron_expression` + `time_zone`, `misfire_policy`, `next_fire_at`, lease columns. Unschedule sets state; it does not delete |
| `job_fire` | One row per fire attempt: `scheduled_for`, `fired_at`, `state`, `error` |
| `job_tenant_binding` | Which tenants a fleet-wide job runs for; opt-out without deleting the trigger |
| `tenant_work_item` | Dispatcher and workflow wake-ups (`tenant_id`, `kind`, `due_at`, `worker_slot`) so workers never poll every tenant database |

Columns: [05a §2](./05a-module-table-contracts.md). Production refuses an in-memory job store ([01 §9](./01-platform-architecture.md)).

No tenant business data lives here.

---

## 12. Repository behavior (persistence)

- Open only with resolved tenant; bind connection to that DB.
- Refuse reuse after tenant switch in the same scope.
- Soft-delete filter automatic for `ISoftDeletable` equivalents.
- `SaveChanges`/flush fills blank audit timestamps/actors from clock + current user when contracts apply.
- Mint concurrency token on successful update when service left it unchanged.

---

## 13. Open schema topics

| Item | Notes |
|---|---|
| Extra access levels (Approve/Export) | Open — not in v1 |
| ABAC facility scope on grants | Open |
| Binding `auth_feature` to feature flags in DDL | Optional later |
| Partitioning beyond the Must list in §2 | Add when purge becomes a mass delete |

---

## Neighbor

- Architecture rules: [01](./01-platform-architecture.md)  
- Security: [09](./09-security-and-rbac.md)
