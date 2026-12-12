# 05a — Table contracts (fresh repository)

**Status: Decided** (2026-11-17). Parent: [05](./05-data-model-and-schema.md). RBAC semantics: [09](./09-security-and-rbac.md).

These columns **are** the blueprint. A fresh repository builds its Alembic revisions from this page and needs no .NET `src/` or SSDT tree. Historical SQL Server scripts are evidence only; the translation table is in [05 §10](./05-data-model-and-schema.md).

## Reading rules

| Shorthand | Meaning |
|---|---|
| `id` | `UUID NOT NULL PRIMARY KEY`, UUIDv7 minted by the app before insert |
| **A** | `created_by UUID NULL`, `created_at TIMESTAMPTZ NOT NULL`, `modified_by UUID NULL`, `modified_at TIMESTAMPTZ NOT NULL`, `concurrency_token VARCHAR(64) NOT NULL` |
| **T** | `modified_by UUID NULL`, `modified_at TIMESTAMPTZ NOT NULL`, `concurrency_token VARCHAR(64) NOT NULL` (value rows with no author) |
| Partitioned | Declarative monthly `RANGE` on the time column; PK is `(id, <time column>)` because Postgres requires the partition key in every unique index. Retention is `DETACH`/`DROP PARTITION`, never a mass `DELETE`. BRIN index on the time column |
| Null | `Y` = nullable |

All times are `TIMESTAMPTZ` in UTC. `access_level` is `SMALLINT` with `CHECK (access_level IN (0,1,2))`. Every tenant table lives in a tenant database; there is no `tenant_id` filter column except on rows copied into fleet-level tooling ([17](./17-tenant-fleet-data-access.md)).

`seq BIGINT GENERATED ALWAYS AS IDENTITY` appears on exactly two tables (`outbox_message`, `change_set`) because those two need a strict monotonic cursor. It is never a primary key and never leaves the server ([05 §2](./05-data-model-and-schema.md)).

---

## 1. Control plane database

### `tenant_registry`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `key` | VARCHAR(128) | | UNIQUE; immutable after provision; used by `X-Tenant-Key` |
| `display_name` | VARCHAR(256) | | |
| `status` | VARCHAR(32) | | Lifecycle state ([16](./16-tenant-lifecycle-and-control-plane.md)) |
| `cluster_id` | UUID | | FK → `tenant_cluster(id)` |
| `region` | VARCHAR(32) | | Residency ([18](./18-tenant-placement-residency-and-cost.md)) |
| `schema_version` | VARCHAR(64) | | Last applied Alembic revision |
| `migration_state` | VARCHAR(32) | | `current` / `pending` / `running` / `quarantined` |
| `last_migration_at` | TIMESTAMPTZ | Y | |
| `database_reference` | TEXT | | Secret-store identifier. **Never** a password or full DSN |
| `primary_host` | VARCHAR(256) | Y | |
| `created_at` / `updated_at` | TIMESTAMPTZ | | |
| `concurrency_token` | VARCHAR(64) | | Guards registry edits |

### `tenant_host`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `tenant_id` | UUID | | FK → `tenant_registry(id)` |
| `host` | VARCHAR(256) | | UNIQUE, lower-cased; only a verified host resolves a tenant |

### `tenant_cluster`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `code` | VARCHAR(64) | | UNIQUE |
| `region` | VARCHAR(32) | | |
| `dsn_reference` | TEXT | | Secret-store identifier for the server, not a tenant database |
| `tier` | VARCHAR(32) | | Placement class |
| `capacity_tenants` | INT | | Placement envelope ([016](../Decisions/016-tenant-placement-and-fleet-scale.md)) |
| `created_at` / `updated_at` | TIMESTAMPTZ | | |
| `concurrency_token` | VARCHAR(64) | | |

---

## 2. Platform database

Shared operational stores only. **No tenant business data.**

### `platform_schema_version`

| Column | Type | Null | Rule |
|---|---|---|---|
| `version` | VARCHAR(32) | | PK |
| `applied_at` | TIMESTAMPTZ | | |

### `job_definition`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `code` | VARCHAR(128) | | UNIQUE; module-declared job type constant |
| `module` | VARCHAR(128) | | Declaring module |
| `handler_key` | VARCHAR(256) | | Resolves to a registered handler; sync refuses unknown keys |
| `is_active` | BOOLEAN | | Retire by deactivate |
| **A** | | | |

### `job_trigger`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `job_definition_id` | UUID | | FK → `job_definition(id)` |
| `tenant_id` | UUID | Y | NULL = platform-wide trigger |
| `kind` | SMALLINT | | `CHECK (kind IN (1,2))` — 1 one-shot, 2 recurring |
| `cron_expression` | VARCHAR(128) | Y | Required when `kind = 2` |
| `run_at` | TIMESTAMPTZ | Y | Required when `kind = 1` |
| `time_zone` | VARCHAR(64) | | Cron evaluation zone; default `UTC` |
| `payload` | JSONB | Y | Ids and codes only; payload guard on write |
| `misfire_policy` | SMALLINT | | `CHECK (misfire_policy IN (1,2,3))` — 1 fire-now, 2 skip-to-next, 3 fire-all-missed |
| `next_fire_at` | TIMESTAMPTZ | Y | Dispatcher cursor; indexed |
| `state` | VARCHAR(32) | | `scheduled` / `paused` / `unscheduled` |
| `lease_owner` | VARCHAR(128) | Y | Scheduler instance holding the trigger |
| `lease_expires_at` | TIMESTAMPTZ | Y | Expired lease is reclaimable |
| **A** | | | |

UNIQUE `(job_definition_id, tenant_id, cron_expression)` where `kind = 2` (partial index) so a recurring schedule cannot be registered twice. Unschedule sets `state = 'unscheduled'`; it does not delete history.

### `job_fire`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `trigger_id` | UUID | | FK → `job_trigger(id)` |
| `tenant_id` | UUID | Y | |
| `scheduled_for` | TIMESTAMPTZ | | |
| `fired_at` | TIMESTAMPTZ | | |
| `completed_at` | TIMESTAMPTZ | Y | |
| `state` | VARCHAR(32) | | `running` / `succeeded` / `failed` / `misfired` |
| `attempt_count` | INT | | Default 0 |
| `error` | VARCHAR(1024) | Y | Summary only; never a payload or token |

### `job_tenant_binding`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `job_definition_id` | UUID | | FK → `job_definition(id)` |
| `tenant_id` | UUID | | FK → control-plane tenant id (logical) |
| `is_enabled` | BOOLEAN | | A tenant may be opted out of a fleet-wide job |
| **T** | | | |

UNIQUE `(job_definition_id, tenant_id)`.

### `tenant_work_item`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `tenant_id` | UUID | | |
| `kind` | VARCHAR(32) | | `outbox` / `workflow` / `retention` — what woke the tenant |
| `due_at` | TIMESTAMPTZ | | Indexed with `worker_slot` |
| `worker_slot` | INT | | Partition assignment ([08](./08-hosts-modules-and-runtime.md)) |
| `claim_id` | VARCHAR(32) | Y | |
| `claim_expires_at` | TIMESTAMPTZ | Y | |

UNIQUE `(tenant_id, kind)`. This table is why a worker never polls every tenant database on a timer.

---

## 3. Tenant — identity principals

### `app_user`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `user_name` | VARCHAR(256) | | UNIQUE **within this tenant database** |
| `email` | VARCHAR(256) | Y | Unique when present |
| `display_name` | VARCHAR(256) | | |
| `password_hash` | VARCHAR(500) | Y | Argon2id. NULL for federated-only users |
| `security_stamp` | VARCHAR(128) | | Rotates on credential/role change; invalidates snapshots ([09](./09-security-and-rbac.md)) |
| `is_active` | BOOLEAN | | Inactive fails closed on every authenticated request |
| `lockout_end` | TIMESTAMPTZ | Y | |
| `access_failed_count` | INT | | Default 0 |
| `email_confirmed` | BOOLEAN | | Default FALSE |
| **A** | | | |

No plaintext password, OTP, or token column ever.

### `role`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `code` | VARCHAR(128) | | UNIQUE; immutable |
| `name` | VARCHAR(256) | | |
| `description` | VARCHAR(1024) | Y | |
| `is_system` | BOOLEAN | | System roles cannot be deleted |
| `is_active` | BOOLEAN | | |
| **A** | | | |

### `user_role`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `user_id` | UUID | | FK → `app_user(id)` |
| `role_id` | UUID | | FK → `role(id)` |

UNIQUE `(user_id, role_id)`.

### `external_login`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `user_id` | UUID | | FK → `app_user(id)` |
| `provider` | VARCHAR(64) | | |
| `provider_key` | VARCHAR(256) | | Subject claim; **no tokens stored** |
| `created_at` | TIMESTAMPTZ | | |

UNIQUE `(provider, provider_key)` and UNIQUE `(user_id, provider)`.

### `user_session` — partitioned monthly on `created_at`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK part |
| `user_id` | UUID | | FK → `app_user(id)` |
| `security_stamp` | VARCHAR(128) | | Snapshot at issue; mismatch → reject |
| `created_at` | TIMESTAMPTZ | | PK part, partition key |
| `expires_at` | TIMESTAMPTZ | | |
| `revoked_at` | TIMESTAMPTZ | Y | Set on deactivate / password change / explicit revoke |

Stores ids, stamp, and times only — never a raw access or refresh token.

### `user_authenticator_factor`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `user_id` | UUID | | FK → `app_user(id)`, UNIQUE (one TOTP factor per user) |
| `protected_secret` | VARCHAR(512) | | Envelope-encrypted ([19](./19-data-protection-and-compliance.md)); never logged |
| `is_confirmed` | BOOLEAN | | Unconfirmed factors do not satisfy MFA |
| `created_at` | TIMESTAMPTZ | | |
| `confirmed_at` | TIMESTAMPTZ | Y | |
| `concurrency_token` | VARCHAR(64) | | |

### `user_webauthn_credential`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `user_id` | UUID | | FK → `app_user(id)` |
| `credential_id` | VARCHAR(512) | | UNIQUE |
| `public_key` | BYTEA | | |
| `sign_count` | BIGINT | | Replay guard; must not go backwards |
| `display_name` | VARCHAR(128) | Y | |
| `created_at` | TIMESTAMPTZ | | |

---

## 4. Tenant — RBAC catalog

The legacy binary `permission` definition table is **not** created. Full evaluation order: [09](./09-security-and-rbac.md).

### `auth_feature`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `code` | VARCHAR(128) | | UNIQUE; written by module definition sync only |
| `name` | VARCHAR(256) | | |
| `description` | VARCHAR(1024) | Y | |
| `module` | VARCHAR(128) | | Declaring module |
| `sort_order` | INT | | |
| `is_enabled` | BOOLEAN | | Packaging kill-switch; FALSE denies every child |
| `is_active` | BOOLEAN | | Retire by deactivate |
| **A** | | | |

### `auth_functionality`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `auth_feature_id` | UUID | | FK → `auth_feature(id)` |
| `code` | VARCHAR(128) | | UNIQUE; the executable key (`inventory.vendors`) |
| `short_code` | VARCHAR(64) | Y | UI legacy bind; **never** used for a security decision |
| `kind` | SMALLINT | | `CHECK (kind BETWEEN 1 AND 5)` — presentation metadata only |
| `module` | VARCHAR(128) | | |
| `sort_order` | INT | | |
| `is_active` | BOOLEAN | | Inactive fails closed |
| **A** | | | |

Index `(auth_feature_id, sort_order)`.

### `role_permission` / `user_permission`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `role_id` / `user_id` | UUID | | FK → `role(id)` / `app_user(id)` |
| `auth_functionality_id` | UUID | | FK → `auth_functionality(id)` |
| `access_level` | SMALLINT | | `CHECK (access_level IN (0,1,2))` — 0 Deny wins over any grant |

UNIQUE `(role_id, auth_functionality_id)` and UNIQUE `(user_id, auth_functionality_id)`. There is no `is_denied` bit; Deny is `access_level = 0`.

---

## 5. Tenant — configuration and reference data

### `setting_definition`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `code` | VARCHAR(128) | | UNIQUE; module-declared |
| `name` | VARCHAR(256) | | |
| `description` | VARCHAR(1024) | Y | |
| `module` | VARCHAR(128) | | |
| `value_kind` | SMALLINT | | `CHECK (value_kind BETWEEN 1 AND 6)` — string/int/bool/json/secret/enum |
| `is_secret` | BOOLEAN | | Secret definitions never return plaintext from list APIs |
| `default_value` | VARCHAR(2048) | Y | Never a secret literal |
| `group_path` | VARCHAR(256) | Y | Admin tree path |
| `is_active` | BOOLEAN | | |
| **A** | | | |

### `setting_value`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `setting_definition_id` | UUID | | FK, UNIQUE (one value row per definition) |
| `stored_value` | VARCHAR(2048) | Y | Envelope-encrypted when the definition is secret |
| **T** | | | |

### `feature_definition` / `feature_value`

`feature_definition`: `id`, `code VARCHAR(128)` UNIQUE, `name VARCHAR(256)`, `description VARCHAR(1024)` null, `module VARCHAR(128)`, `default_enabled BOOLEAN`, `is_active BOOLEAN`, **A**.

`feature_value`: `id`, `feature_definition_id UUID` FK UNIQUE, `is_enabled BOOLEAN`, **T**.

Flags are **not** RBAC and never substitute for a permission check.

### `type_ref` / `status_ref`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `namespace` | VARCHAR(128) | | |
| `code` | VARCHAR(128) | | UNIQUE `(namespace, code)` |
| `name` | VARCHAR(256) | | |
| `description` | VARCHAR(1024) | Y | |
| `sort_order` | INT | | |
| `is_system` | BOOLEAN | | |
| `is_active` | BOOLEAN | | Deactivate; never delete a row in use |
| **A** | | | |

`status_ref` adds `is_initial BOOLEAN`, `is_terminal BOOLEAN`, `severity VARCHAR(32)` null.

---

## 6. Tenant — operational

### `outbox_message` — partitioned monthly on `created_at`

| Column | Type | Null | Rule |
|---|---|---|---|
| `seq` | BIGINT | | `GENERATED ALWAYS AS IDENTITY`; strict dispatch cursor; UNIQUE, not the PK |
| `id` | UUID | | PK part |
| `message_id` | UUID | | UNIQUE within partition set; consumer dedupe key |
| `message_type` | VARCHAR(128) | | Module-prefixed constant |
| `payload` | JSONB | | Ids and codes only; payload guard refuses secrets and identifiers |
| `tenant_id` | UUID | | Restored into the handler envelope |
| `tenant_key` | VARCHAR(128) | | |
| `correlation_id` | VARCHAR(128) | | |
| `trace_id` | VARCHAR(128) | Y | |
| `status` | SMALLINT | | `CHECK (status IN (0,1,2,3))` — pending/dispatched/failed/dead |
| `attempt_count` | INT | | |
| `next_attempt_at` | TIMESTAMPTZ | | Indexed with `status` |
| `last_error` | VARCHAR(1024) | Y | Summary only |
| `created_at` | TIMESTAMPTZ | | PK part, partition key |
| `dispatched_at` | TIMESTAMPTZ | Y | |
| `claim_id` | VARCHAR(32) | Y | Dispatcher claim; expired claims are reclaimable |
| `claim_expires_at` | TIMESTAMPTZ | Y | |

### `inbox_message` — partitioned monthly on `created_at`

`id` (PK part), `message_id UUID` UNIQUE, `message_type VARCHAR(128)`, `correlation_id VARCHAR(128)`, `status SMALLINT`, `attempt_count INT`, `last_error VARCHAR(1024)` null, `created_at` (PK part), `completed_at` null. Dedupe is the whole point: the UNIQUE on `message_id` is the contract.

### `idempotency_record`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `scope` | VARCHAR(128) | | Operation family |
| `key` | VARCHAR(256) | | Caller-supplied `Idempotency-Key` |
| `status` | SMALLINT | | in-progress / completed |
| `created_at` | TIMESTAMPTZ | | |
| `completed_at` | TIMESTAMPTZ | Y | |
| `expires_at` | TIMESTAMPTZ | | Purge job deletes expired rows |

UNIQUE `(scope, key)`.

### `audit_entry` — partitioned monthly on `occurred_at`, append-only

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK part |
| `action` | VARCHAR(128) | | |
| `entity_type` | VARCHAR(128) | | |
| `entity_id` | UUID | | |
| `actor_user_id` | UUID | Y | NULL for system actions |
| `impersonator_user_id` | UUID | Y | Set on every support-impersonation action ([10 §2](./10-base-capability-matrix.md)) |
| `tenant_id` | UUID | | |
| `details` | JSONB | Y | Field names and safe codes only — never values, tokens, or identifiers |
| `occurred_at` | TIMESTAMPTZ | | PK part, partition key |
| `prev_hash` | BYTEA | Y | Hash chain for tamper evidence ([19](./19-data-protection-and-compliance.md)) |
| `entry_hash` | BYTEA | | |

No UPDATE or DELETE grant on this table for the application role; retention detaches partitions.

### `change_set`

| Column | Type | Null | Rule |
|---|---|---|---|
| `seq` | BIGINT | | `GENERATED ALWAYS AS IDENTITY`; history/CDC cursor; UNIQUE, not the PK |
| `id` | UUID | | PK |
| `tenant_id` | UUID | | |
| `root_type` | VARCHAR(64) | | |
| `root_id` | UUID | | |
| `group_code` | VARCHAR(128) | | Display grouping |
| `action` | VARCHAR(32) | | |
| `actor_user_id` | UUID | Y | |
| `actor_display` | VARCHAR(256) | Y | Denormalized for history rendering |
| `occurred_at` | TIMESTAMPTZ | | BRIN |
| `correlation_id` | VARCHAR(128) | Y | |
| `stage_id` | UUID | Y | FK → `change_history_stage(id)` |

### `field_change`

`id` PK, `change_set_id UUID` FK → `change_set(id)` `ON DELETE CASCADE`, `field_code VARCHAR(128)`, `field_display VARCHAR(256)`, `old_value VARCHAR(2000)` null, `new_value VARCHAR(2000)` null, `old_key VARCHAR(128)` null, `new_key VARCHAR(128)` null. Values are written only for fields a module marked history-safe.

### `change_history_stage`

`id` PK, `tenant_id UUID`, `payload JSONB`, `created_at`, `completed_at` null. Retention staging for the history writer.

### `workflow_instance`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `definition_code` | VARCHAR(128) | | |
| `version` | INT | | Captured at start; an in-flight instance keeps its version ([08](./08-hosts-modules-and-runtime.md)) |
| `status` | SMALLINT | | running / completed / failed / cancelled / poison |
| `input` / `output` | JSONB | Y | Ids and codes only |
| `correlation_id` | VARCHAR(128) | | |
| `created_at` | TIMESTAMPTZ | | |
| `completed_at` | TIMESTAMPTZ | Y | |
| `last_error` | VARCHAR(1024) | Y | |
| `lease_owner` | VARCHAR(128) | Y | One worker owns an instance |
| `lease_expires_at` | TIMESTAMPTZ | Y | Expired lease → resume via `tenant_work_item` |
| `wake_at` | TIMESTAMPTZ | Y | Durable long timer; survives deploys |

### `dead_letter`

`id` PK, `source VARCHAR(32)` (`outbox` / `inbox` / `job` / `workflow`), `message_type VARCHAR(128)`, `payload JSONB`, `tenant_id UUID`, `attempt_count INT`, `last_error VARCHAR(1024)` null, `created_at`, `replayed_at` null, `replayed_by UUID` null. Replay is an audited admin action ([10 §1](./10-base-capability-matrix.md)).

---

## 7. Communication

### `communication_template`

`id` PK, `code VARCHAR(128)`, `channel VARCHAR(16)`, `locale VARCHAR(16)`, `version INT`, `subject VARCHAR(512)`, `body_text TEXT`, `is_active BOOLEAN`, **A**. UNIQUE `(code, channel, locale, version)`.

### `communication_delivery`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `channel` | VARCHAR(16) | | `CHECK (channel IN ('email','sms'))` |
| `template_code` | VARCHAR(128) | Y | |
| `recipient` | VARCHAR(320) | | |
| `locale` | VARCHAR(16) | Y | |
| `merge_json` | JSONB | Y | Merge **keys**, not patient or payment data |
| `status` | VARCHAR(32) | | queued / sent / bounced / complained / suppressed / failed |
| `provider_message_id` | VARCHAR(256) | Y | Correlates bounce and complaint webhooks |
| `attempt_count` | INT | | Default 0 |
| `last_error` | VARCHAR(1024) | Y | |
| `created_by` | UUID | Y | |
| `created_at` | TIMESTAMPTZ | | BRIN |
| `completed_at` | TIMESTAMPTZ | Y | |
| `concurrency_token` | VARCHAR(64) | | |

Never store an OTP code here — only the fact that one was sent.

### `communication_suppression`

`id` PK, `channel VARCHAR(16)`, `address_normalized VARCHAR(320)`, `reason VARCHAR(32)` (`bounce` / `complaint` / `manual` / `unsubscribe`), `is_active BOOLEAN`, **A**. UNIQUE `(channel, address_normalized)`. Bounce and complaint ingestion writes here before the next send attempt.

### `sending_domain`

`id` PK, `domain VARCHAR(256)` UNIQUE, `spf_status VARCHAR(16)`, `dkim_selector VARCHAR(64)` null, `dkim_status VARCHAR(16)`, `dmarc_status VARCHAR(16)`, `is_verified BOOLEAN`, `verified_at` null, **A**. Per-tenant sending identity; unverified domains cannot send.

---

## 8. Notifications

### `notification_item` — partitioned monthly on `created_at`

`id` (PK part), `user_id UUID` FK → `app_user(id)`, `title VARCHAR(256)`, `body VARCHAR(2000)`, `href VARCHAR(512)` null, `is_read BOOLEAN`, `created_at` (PK part), `read_at` null. Index `(user_id, is_read)` for the unread badge.

### `notification_preference`

`user_id UUID` PK and FK → `app_user(id)`, `in_app_enabled BOOLEAN`, `email_enabled BOOLEAN`, `quiet_hours_start SMALLINT` null, `quiet_hours_end SMALLINT` null, **T**.

---

## 9. Documents

### `document_item`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `owner_user_id` | UUID | | FK → `app_user(id)` |
| `file_name` | VARCHAR(512) | | Caller never supplies a storage path |
| `content_type` | VARCHAR(256) | | Allow-list enforced on upload |
| `byte_length` | BIGINT | | Size cap enforced on upload |
| `storage_key` | VARCHAR(1024) | | Server-built `{tenant_key}/{id}.{ext}` |
| `scan_status` | SMALLINT | | `CHECK (scan_status IN (0,1,2,3))` — 0 pending, 1 clean, 2 infected, 3 scan-failed. Download allowed only on 1 |
| `quarantined_at` | TIMESTAMPTZ | Y | Set when the scanner reports 2 or 3 |
| `is_archived` | BOOLEAN | | |
| **A** | | | |

### `document_grant`

`id` PK, `document_id UUID` FK → `document_item(id)`, `grantee_user_id UUID` FK → `app_user(id)`, `can_read BOOLEAN`, `can_write BOOLEAN`, `created_at`. UNIQUE `(document_id, grantee_user_id)`. This is a record check, evaluated after load — not a replacement for the functionality permission.

### `document_ai_job`

`id` PK, `document_id UUID` FK → `document_item(id)`, `state VARCHAR(32)`, `message VARCHAR(256)`, `page_count INT`, `language_codes VARCHAR(512)` null, `confidence_band VARCHAR(32)` null, `model VARCHAR(128)` null, `character_count INT`, `has_text BOOLEAN`, `created_at`, `completed_at` null, `modified_at`, `concurrency_token VARCHAR(64)`.

**There is no OCR text column and no prompt or completion column.** Metadata only ([01 §1](./01-platform-architecture.md)).

---

## 10. Reporting

### `report_definition_setting`

`id` PK, `definition_code VARCHAR(128)` UNIQUE, `is_enabled BOOLEAN`, `allowed_formats VARCHAR(64)` null, `display_name_override VARCHAR(256)` null, `category_override VARCHAR(128)` null, **T**.

### `report_custom_definition`

`id` PK, `code VARCHAR(128)` UNIQUE, `name VARCHAR(128)`, `category VARCHAR(128)`, `owner_user_id UUID` FK → `app_user(id)`, `visibility VARCHAR(16)` (`private` / `shared`), `status VARCHAR(16)` (`draft` / `published`), `current_version INT` null, **A**.

### `report_definition_version`

`id` PK, `custom_definition_id UUID` FK → `report_custom_definition(id)` `ON DELETE CASCADE`, `version INT`, `definition_json JSONB`, `created_by UUID` null, `created_at`. UNIQUE `(custom_definition_id, version)`. Versions are immutable once published.

### `report_definition_grant`

`id` PK, `definition_code VARCHAR(128)`, `role_id UUID` FK → `role(id)`, `can_view BOOLEAN`, `can_run BOOLEAN`, `can_export BOOLEAN`, `created_by` null, `created_at`. UNIQUE `(definition_code, role_id)`.

### `report_execution`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `definition_code` | VARCHAR(128) | | |
| `definition_version` | INT | Y | |
| `requested_by_user_id` | UUID | | FK → `app_user(id)` |
| `kind` | VARCHAR(16) | | `view` / `export` / `schedule` |
| `state` | VARCHAR(32) | | |
| `parameters_json` | JSONB | Y | Filter codes and ids only |
| `row_count` | INT | Y | |
| `duration_ms` | INT | Y | |
| `error_code` | VARCHAR(64) | Y | Code, not a message with data in it |
| `correlation_id` | VARCHAR(64) | Y | |
| `export_job_id` | UUID | Y | FK → `report_export_job(id)` |
| `schedule_id` | UUID | Y | FK → `report_export_schedule(id)` |
| `created_at` | TIMESTAMPTZ | | BRIN |
| `completed_at` | TIMESTAMPTZ | Y | |
| `concurrency_token` | VARCHAR(64) | | |

### `report_export_job`

`id` PK, `requested_by_user_id UUID` FK → `app_user(id)`, `definition_code VARCHAR(128)`, `definition_version INT` null, `format VARCHAR(16)`, `state VARCHAR(32)`, `parameters_json JSONB` null, `row_count INT` null, `file_name VARCHAR(512)` null, `content_type VARCHAR(256)` null, `byte_length BIGINT` null, `storage_key VARCHAR(1024)` null, `error_summary VARCHAR(2000)` null, `execution_id UUID` null, `schedule_id UUID` null, `source VARCHAR(16)` null, `created_at`, `started_at` null, `completed_at` null, `expires_at` null, `concurrency_token VARCHAR(64)`. Expired jobs purge both the row and the stored artifact.

### `report_export_schedule`

`id` PK, `owner_user_id UUID` FK → `app_user(id)`, `definition_code VARCHAR(128)`, `definition_version INT` null, `format VARCHAR(16)`, `cron_expression VARCHAR(128)`, `time_zone VARCHAR(64)`, `parameters_json JSONB` null, `is_enabled BOOLEAN`, `last_run_at` null, `last_job_id UUID` null, `paused_at` null, `is_deleted BOOLEAN DEFAULT FALSE`, **A**. The schedule row is the product record; the firing trigger lives in the Platform `job_trigger` table.

### `report_subscription`

`id` PK, `schedule_id UUID` FK → `report_export_schedule(id)` `ON DELETE CASCADE`, `recipient_user_id UUID` null FK → `app_user(id)`, `recipient_role_id UUID` null FK → `role(id)`, `channel VARCHAR(16)`, `is_enabled BOOLEAN`, `is_deleted BOOLEAN DEFAULT FALSE`, **A**.

`CHECK ((recipient_user_id IS NULL) <> (recipient_role_id IS NULL))` — exactly one recipient.

### `report_delivery`

`id` PK, `subscription_id UUID` FK `ON DELETE CASCADE`, `export_job_id UUID` null FK → `report_export_job(id)`, `recipient_user_id UUID` FK → `app_user(id)`, `state VARCHAR(32)`, `attempt_count INT`, `error_code VARCHAR(64)` null, `delivered_at` null, `created_at`.

### `report_dashboard` / `report_dashboard_widget`

`report_dashboard`: `id` PK, `name VARCHAR(128)`, `description VARCHAR(512)` null, `owner_user_id UUID` FK, `visibility VARCHAR(16)`, `layout_json JSONB` null, `is_archived BOOLEAN`, **A**.

`report_dashboard_widget`: `id` PK, `dashboard_id UUID` FK `ON DELETE CASCADE`, `widget_type VARCHAR(32)`, `definition_code VARCHAR(128)`, `parameters_json JSONB` null, `options_json JSONB` null, `sort_order INT`, **A**.

---

## 11. Approvals, entitlements, metering

### `approval_request`

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `subject` | VARCHAR(256) | | |
| `reference_type` | VARCHAR(64) | Y | |
| `reference_code` | VARCHAR(128) | Y | |
| `state` | VARCHAR(32) | | pending / approved / rejected / cancelled |
| `requester_user_id` | UUID | | FK → `app_user(id)` |
| `assignee_user_id` | UUID | | FK → `app_user(id)` |
| `decision_note` | VARCHAR(1000) | Y | |
| `workflow_instance_id` | UUID | Y | FK → `workflow_instance(id)` |
| `created_at` | TIMESTAMPTZ | | |
| `decided_at` | TIMESTAMPTZ | Y | |
| `concurrency_token` | VARCHAR(64) | | Stale decide → 409 |

### `tenant_entitlement`

`id` PK, `code VARCHAR(128)` UNIQUE, `limit_value BIGINT`, `used_value BIGINT`, **T**. Source of the per-tenant caps that rate limiting and resource governance read ([01 §10](./01-platform-architecture.md)).

### `usage_event` (metering — Should)

`id` PK, `meter_code VARCHAR(128)`, `quantity BIGINT`, `occurred_at TIMESTAMPTZ` (BRIN), `subject_id UUID` null, `idempotency_key VARCHAR(256)` UNIQUE. Append-only; recording the same key twice is a no-op.

### `usage_rollup`

`id` PK, `meter_code VARCHAR(128)`, `period_start TIMESTAMPTZ`, `period_grain VARCHAR(8)` (`hour` / `day` / `month`), `quantity BIGINT`, `exported_at TIMESTAMPTZ` null. UNIQUE `(meter_code, period_start, period_grain)`. `exported_at` is the billing-provider export seam.

---

## 12. Webhooks

### `webhook_endpoint`

`id` PK, `name VARCHAR(128)`, `direction VARCHAR(16)` (`outbound` / `inbound`), `target_url VARCHAR(2048)` null, `event_types VARCHAR(1024)`, `signing_secret_protected VARCHAR(512)`, `signing_secret_previous VARCHAR(512)` null, `is_enabled BOOLEAN`, **A**.

`target_url` is tenant-supplied and therefore passes the egress guard before every call ([19](./19-data-protection-and-compliance.md)). `signing_secret_previous` exists so rotation overlaps.

### `webhook_delivery` — partitioned monthly on `created_at`

`id` (PK part), `endpoint_id UUID` FK → `webhook_endpoint(id)`, `event_type VARCHAR(128)`, `delivery_key VARCHAR(64)`, `payload_json JSONB`, `state VARCHAR(32)`, `http_status INT` null, `error_summary VARCHAR(512)` null, `attempt_count INT`, `created_at` (PK part), `completed_at` null, `concurrency_token VARCHAR(64)`.

### `webhook_inbox`

`id` PK, `endpoint_id UUID` FK → `webhook_endpoint(id)`, `delivery_key VARCHAR(64)`, `event_type VARCHAR(128)`, `payload_json JSONB`, `received_at TIMESTAMPTZ`. UNIQUE `(endpoint_id, delivery_key)` — the replay guard.

---

## 13. Privacy, localization, integrations, grid, API keys

### `legal_hold`

`id` PK, `subject_type VARCHAR(64)`, `subject_id UUID`, `reason VARCHAR(512)` null, `held_at TIMESTAMPTZ`, `held_by_user_id UUID` null FK → `app_user(id)`, `released_at TIMESTAMPTZ` null, `concurrency_token VARCHAR(64)`. UNIQUE `(subject_type, subject_id)`. An active hold blocks erase and retention purge for that subject.

### `user_display_preference`

`user_id UUID` PK and FK → `app_user(id)`, `locale VARCHAR(16)` null, `time_zone VARCHAR(64)` null (IANA name), **T**. First entry in the display-timezone resolution order ([13](./13-ui-contracts-auth-and-data.md)).

### `tenant_integration`

`id` PK, `code VARCHAR(128)` UNIQUE, `is_enabled BOOLEAN`, `has_credentials BOOLEAN`, `non_secret_config JSONB` null, `secrets_protected TEXT` null (envelope-encrypted), **T**. List APIs return `has_credentials`, never the secret.

### `user_grid_view`

`id` PK, `user_id UUID` FK → `app_user(id)`, `grid_id VARCHAR(64)`, `name VARCHAR(80)`, `is_default BOOLEAN`, `payload JSONB`, `is_deleted BOOLEAN DEFAULT FALSE`, **A**.

Partial unique index `(user_id, grid_id, name) WHERE NOT is_deleted` so a deleted view's name can be reused.

### `api_key` (Should — external API access)

| Column | Type | Null | Rule |
|---|---|---|---|
| `id` | UUID | | PK |
| `name` | VARCHAR(128) | | |
| `prefix` | VARCHAR(16) | | UNIQUE; plaintext identifier shown in lists and logs so a key is traceable without storing it |
| `key_hash` | VARCHAR(256) | | Argon2id of the secret; the secret is shown once at creation and never again |
| `user_id` | UUID | Y | FK → `app_user(id)`; NULL for a service account key |
| `rate_limit_per_minute` | INT | Y | Per-key cap; NULL falls back to the tenant cap |
| `expires_at` | TIMESTAMPTZ | Y | Required by policy; a key without expiry needs an explicit override |
| `last_used_at` | TIMESTAMPTZ | Y | Written best-effort, not on the hot path |
| `revoked_at` | TIMESTAMPTZ | Y | Revoked keys fail closed immediately |
| **A** | | | |

### `api_key_functionality`

`id` PK, `api_key_id UUID` FK → `api_key(id)` `ON DELETE CASCADE`, `auth_functionality_id UUID` FK → `auth_functionality(id)`, `access_level SMALLINT` `CHECK (access_level IN (0,1,2))`. UNIQUE `(api_key_id, auth_functionality_id)`.

A key's effective access is the **intersection** of its scopes and the owning user's permissions; a key can never exceed its owner.

---

## Neighbor

- Schema rules and conventions: [05](./05-data-model-and-schema.md)
- RBAC evaluation: [09](./09-security-and-rbac.md)
- Fleet migration of these tables: [17](./17-tenant-fleet-data-access.md)
- Classification and encryption of these columns: [19](./19-data-protection-and-compliance.md)
