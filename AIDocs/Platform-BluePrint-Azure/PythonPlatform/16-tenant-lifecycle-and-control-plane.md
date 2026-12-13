# 16 — Tenant lifecycle and control plane

**Status: Decided** (2026-11-17).  
Rules: [01 §5](./01-platform-architecture.md). Registry columns: [05 §4](./05-data-model-and-schema.md). Fleet data access: [17](./17-tenant-fleet-data-access.md). Placement: [18](./18-tenant-placement-residency-and-cost.md). Erasure and keys: [19](./19-data-protection-and-compliance.md). Scale envelope ADR: [016](../Decisions/016-tenant-placement-and-fleet-scale.md).

The control plane is the **only** authority for "does this tenant exist, is it allowed to serve traffic, and which database answers for it". Nothing is built yet; this document is the build target.

---

## 1. Tenant state machine

| State | Meaning | Tenant DB exists | Serves traffic |
|---|---|---|---|
| `provisioning` | Database being created, migrated, definition-synced | partially | No |
| `provision_failed` | Provision aborted; safe to retry or abandon | maybe | No |
| `active` | Normal operation | Yes | Yes |
| `suspended` | Commercial or administrative hold; data intact | Yes | No (read APIs also refused) |
| `retired` | Closed account inside the restore grace window | Yes | No |
| `purged` | Database dropped, keys destroyed, certificate issued | No | No |

`migrating` is **not** a state — a cluster move is a flag (`move_state`) on an `active` tenant ([18 §4](./18-tenant-placement-residency-and-cost.md)), and a fleet schema migration is `migration_state` ([17 §5](./17-tenant-fleet-data-access.md)). Keeping those off the lifecycle enum prevents a migration bug from looking like an account closure.

### Allowed transitions

| From | To | Trigger | Guard |
|---|---|---|---|
| — | `provisioning` | `POST /tenants` | key unique and free; cluster chosen ([18 §3](./18-tenant-placement-residency-and-cost.md)) |
| `provisioning` | `active` | provisioner success | migrations at head **and** definition sync green |
| `provisioning` | `provision_failed` | provisioner error / timeout | error recorded in `status_reason` |
| `provision_failed` | `provisioning` | retry | same key, same cluster unless operator overrides |
| `provision_failed` | `purged` | abandon | partial database dropped |
| `active` | `suspended` | `POST /tenants/{key}/suspend` | reason code required |
| `suspended` | `active` | `POST /tenants/{key}/resume` | — |
| `active` \| `suspended` | `retired` | `POST /tenants/{key}/retire` | export offered; `purge_after` set |
| `retired` | `active` | `POST /tenants/{key}/resume` | only inside the grace window |
| `retired` | `purged` | `POST /tenants/{key}/purge` | two-person approval + `purge_after` elapsed + no legal hold |

Everything else is refused with **409** and code `tenant_state_invalid`. Transitions are applied with the registry row's `concurrency_token`; a stale token is **409** — two operators cannot race a suspend against a purge.

**Decided:** `purged` is terminal. A key is never reused. Re-onboarding the same customer creates a new key.

Grace window default: `retired → purged` no earlier than **30 days**, and `purge_after` is stored on the row so the value in force at retirement survives a later policy change.

---

## 2. HTTP semantics per state (Decided)

Applies to every inbound request on `api` and `bff` after tenant resolution and **before** authentication, because an unknown or closed tenant must never reach a credential check.

| Condition | Status | `code` | Headers | Why this status |
|---|---|---|---|---|
| `active` | normal | — | — | — |
| `provisioning` | **503** | `tenant_provisioning` | `Retry-After: 30` | The tenant exists and will serve shortly; 503 is the only retryable-by-design class |
| `provision_failed` | **503** | `tenant_unavailable` | `Retry-After: 300` | Operator action pending; not the caller's fault |
| `suspended` | **403** | `tenant_suspended` | — | The caller is correctly addressing a real tenant and must be told to stop, not to retry. 402 would imply self-service payment clears it; suspension is also used for abuse and legal holds |
| `retired` | **404** | `tenant_not_found` | — | A closed account must be indistinguishable from a key that never existed |
| `purged` | **404** | `tenant_not_found` | — | Same |
| unknown key / unverified host | **404** | `tenant_not_found` | — | Anti-enumeration; see §6 |
| plan/entitlement exhausted (seats, storage, documents) | **402** | `tenant_quota_exceeded` | — | Commercial limit; only money or a plan change clears it. Retrying is pointless |
| request rate or concurrency limit | **429** | `tenant_rate_limited` | `Retry-After: <seconds>` | Time clears it ([01 §10](./01-platform-architecture.md)) |

**Decided justification for 402 vs 429:** the distinction is *what clears the condition*. If waiting clears it, it is 429. If only a commercial action clears it, it is 402. An entitlement counter that resets monthly is still 402 — a client must not hot-loop for 20 days.

**Decided:** the 404 for `retired`/`purged`/unknown is produced on an identical code path with an identical body and no timing branch (the negative cache in §6 makes the three cases cost the same). Operators distinguish them in the control plane, never over the public API.

Response body is the standard envelope ([01 §7](./01-platform-architecture.md)):

```json
{ "success": false, "status": 403, "code": "tenant_suspended",
  "message": "This workspace is suspended. Contact your administrator.",
  "correlation_id": "..." }
```

`status_reason` is **never** echoed to the caller — it holds operator notes.

### Exempt paths

`/health/live`, `/health/ready`, `/.well-known/*`, the OAuth token endpoint's tenant-independent metadata, and control-plane admin routes do not run tenant-state enforcement. Control-plane admin routes authenticate against the platform operator realm, not tenant RBAC.

---

## 3. Control-plane schema additions

Extends `tenant_registry` in [05 §4](./05-data-model-and-schema.md). Control plane holds **routing and lifecycle metadata only** — never business rows, never a plaintext database password.

### `tenant_registry` (full column set)

| Column | Type | Notes |
|---|---|---|
| `id` | `UUID` PK | UUIDv7 |
| `key` | `VARCHAR(63)` | Immutable, unique, lowercase `^[a-z][a-z0-9-]{2,62}$` (fits a DNS label and a Postgres database name) |
| `display_name` | `VARCHAR(200)` | Mutable (see rename, §4) |
| `status` | `VARCHAR(20)` | CHECK in the §1 set |
| `status_reason` | `TEXT` | Operator-facing only |
| `status_changed_at` / `status_changed_by` | `TIMESTAMPTZ` / `VARCHAR(200)` | Operator principal, not a tenant user |
| `cluster_id` | `UUID` FK → `tenant_cluster(id)` | Placement; defined in [18 §2](./18-tenant-placement-residency-and-cost.md) |
| `data_region` | `VARCHAR(20)` | `eu` \| `us` \| …; must equal the cluster's region ([18 §5](./18-tenant-placement-residency-and-cost.md)) |
| `tier` | `VARCHAR(20)` | `trial` \| `standard` \| `large` \| `dedicated` ([18 §4](./18-tenant-placement-residency-and-cost.md)) |
| `database_reference` | `VARCHAR(200)` | Secret-store path, e.g. `kv/tenants/{key}/db`. **Never** a DSN with a password |
| `database_name` | `VARCHAR(63)` | Usually `t_{key}` |
| `schema_version` | `VARCHAR(40)` | Alembic revision currently applied — see [17 §5](./17-tenant-fleet-data-access.md) |
| `migration_state` | `VARCHAR(20)` | `pending` \| `running` \| `current` \| `failed` \| `quarantined` — [17 §5](./17-tenant-fleet-data-access.md) |
| `last_migration_at` | `TIMESTAMPTZ` | |
| `last_migration_error` | `TEXT` | Truncated, redacted |
| `move_state` | `VARCHAR(20)` | `none` \| `copying` \| `read_only` \| `verifying` — [18 §4](./18-tenant-placement-residency-and-cost.md) |
| `plan_code` | `VARCHAR(40)` | Entitlement package |
| `trial_ends_at` | `TIMESTAMPTZ` NULL | Self-service trials (§8) |
| `purge_after` | `TIMESTAMPTZ` NULL | Set at retirement |
| `legal_hold` | `BOOLEAN` | Blocks retire→purge and retention purges ([19 §10](./19-data-protection-and-compliance.md)) |
| `key_material_id` | `UUID` NULL | Per-tenant DEK handle for crypto-shredding ([19 §4](./19-data-protection-and-compliance.md)) |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | |
| `concurrency_token` | `VARCHAR(50)` | Every lifecycle write compares it |

Indexes: unique `(key)`; `(status)`; `(cluster_id, status)`; `(migration_state)` partial `WHERE migration_state <> 'current'`; `(purge_after)` partial `WHERE status = 'retired'`.

### `tenant_host`

`id`, `host` (unique, lowercase, punycode-normalized), `tenant_id` FK, `is_verified`, `verified_at`, `verification_method` (`dns-txt` \| `operator`), `created_at`. **Decided:** an unverified host resolves to nothing — it returns the §2 404. Host verification is a control-plane operation, not a tenant self-service write.

### `tenant_lifecycle_event`

Append-only operator trail, separate from tenant `audit_entry` because it must survive the tenant database: `id`, `tenant_id`, `from_status`, `to_status`, `action`, `actor`, `actor_ip`, `reason_code`, `approval_id` NULL, `occurred_at`, `detail_json` (ids and codes only). Retained **10 years** — it is the evidence that a purge was authorized.

### `tenant_deletion_certificate`

`id`, `tenant_id`, `tenant_key`, `issued_at`, `database_name`, `cluster_id`, `export_manifest_sha256`, `export_bytes`, `row_count_total`, `key_material_id`, `key_destroyed_at`, `backup_residual_until`, `storage_prefixes_deleted`, `operator`, `approver`, `signature` (detached signature over the canonical JSON, KMS asymmetric key — [19 §4](./19-data-protection-and-compliance.md)). Retained **10 years**; the tenant row may be deleted, the certificate may not.

---

## 4. Lifecycle APIs

Namespace `/api/v1/control/tenants`, served by `api` under the platform-operator realm. Every mutating call takes `If-Match` with the registry `concurrency_token` and an `Idempotency-Key`.

| Operation | Route | Sync/async | Result |
|---|---|---|---|
| Provision | `POST /` | **202** + `operation_id` | status `provisioning` → `active` |
| Get | `GET /{key}` | 200 | Registry projection (no secrets) |
| List | `GET /?status=&cluster_id=&migration_state=` | 200 | Keyset paged |
| Suspend | `POST /{key}/suspend` | 200 | Body: `reason_code`, `note` |
| Resume | `POST /{key}/resume` | 200 | From `suspended` or in-grace `retired` |
| Retire | `POST /{key}/retire` | 200 | Sets `purge_after`; offers export |
| Export | `POST /{key}/export` | **202** + `operation_id` | Full-tenant export bundle (§5) |
| Purge | `POST /{key}/purge` | **202** + `operation_id` | Requires second approval |
| Clone for support | `POST /{key}/support-clone` | **202** + `operation_id` | §4.1 |
| Rename | `PATCH /{key}` | 200 | `display_name` only |
| Rotate DB credential | `POST /{key}/rotate-credential` | 202 | [19 §6](./19-data-protection-and-compliance.md) |
| Host add / verify | `POST /{key}/hosts`, `POST /{key}/hosts/{id}/verify` | 200 | |

**Decided rules**

1. `key` is **immutable**. Rename changes `display_name` only. The key is in database names, storage prefixes, cache keys, log attributes, and backup paths; renaming it is a migration, not an edit.
2. Long operations return **202** with an `operation_id`; state lives in the control plane's `tenant_operation` table (`id`, `tenant_id`, `kind`, `state`, `started_at`, `finished_at`, `error`, `progress_json`). Poll `GET /operations/{id}`.
3. Provision is **idempotent by key**: a repeat with the same `Idempotency-Key` returns the original operation; a different payload for an existing key is **409**.
4. Provision steps, in order, all-or-nothing: reserve key → choose cluster → create role and database → apply tenant migrations to head → definition sync ([17 §6](./17-tenant-fleet-data-access.md)) → create storage prefix → mint tenant DEK → bootstrap first admin invite → set `active`. Failure at any step sets `provision_failed` and leaves the partial database for inspection; the retry is destructive-then-recreate, never "continue from the middle".
5. Suspend and retire take effect within the cache TTL (§6) and immediately on explicit invalidation. Suspend also revokes active sessions and refresh tokens for that tenant ([015](../Decisions/015-authorization-server-choice.md)).
6. Purge requires: `status = retired`, `now() >= purge_after`, `legal_hold = false`, an export that completed or was explicitly waived, and a **different** operator as approver.

### 4.1 Clone for support

Reproducing a tenant bug must never be ad-hoc access to production rows.

| Rule | Value |
|---|---|
| Authorization | Operator request + **tenant consent record** (ticket id + tenant admin approval) or a documented break-glass with a P1 incident id |
| Target | A support database on a cluster in the **same region** ([18 §5](./18-tenant-placement-residency-and-cost.md)) |
| Content | Schema + non-regulated data. Columns classified `regulated` are masked or dropped during clone ([19 §2](./19-data-protection-and-compliance.md)) |
| Identity | `app_user` passwords, MFA secrets, sessions, API keys and tokens are **not** cloned |
| Lifetime | `expires_at` default **72 hours**; a scheduled job drops expired clones with no exception path |
| Registry | A clone gets a registry row with `tier = support`, is never routed by `tenant_host`, and is refused by the public resolver |
| Trail | `tenant_lifecycle_event` rows for create, access grant, and drop |

---

## 5. Offboarding: export, verified deletion, certificate

Offboarding is one operation with three gates, not a `DROP DATABASE`.

### Step 1 — Export

| Item | Rule |
|---|---|
| Scope | Every tenant table, plus object-storage objects under `{tenant_key}/`, plus the tenant's audit chain and checkpoints ([19 §7](./19-data-protection-and-compliance.md)) |
| Format | Newline-delimited JSON per table (schema-stable, tool-neutral) + the original binaries + `manifest.json` |
| Manifest | Per table: name, row count, SHA-256 of the file; per object: key, bytes, SHA-256; plus `schema_version` and export start/end |
| Delivery | Written to an object-storage prefix in the tenant's region, server-side encrypted, with a **7-day** download window and a one-time signed URL per file |
| Verification | Re-read every file and recompute hashes before the export is marked complete. A hash mismatch fails the export; purge cannot proceed on an unverified export |

### Step 2 — Verified deletion

Ordered, each step recorded on the operation:

1. Destroy the per-tenant DEK and its wrapped copies (crypto-shred — [19 §5](./19-data-protection-and-compliance.md)). Everything classified `regulated` becomes unreadable immediately, **including in existing backups**.
2. Delete object-storage objects under `{tenant_key}/` (including versioned and soft-deleted versions); confirm the prefix lists empty.
3. Revoke the tenant's database role, terminate its backends, `DROP DATABASE`.
4. Delete `tenant_host` rows; purge the registry cache fleet-wide (§6).
5. Delete the tenant's rows from the Platform DB (`job_tenant_binding`, `tenant_work_item`) and from queue state.
6. Set `status = purged`, clear `database_reference` and `key_material_id`, keep `key` reserved forever.
7. Re-verify: database absent from `pg_database`, storage prefix empty, no Platform rows, no resolvable host. A failed re-verify leaves the operation `failed` and pages the on-call.

### Step 3 — Certificate

A `tenant_deletion_certificate` row (§3) is written and signed, then delivered to the customer. It states explicitly:

> Live data was deleted on `{key_destroyed_at}`. Encrypted backups containing ciphertext for this tenant expire by `{backup_residual_until}`. The encryption key required to read that ciphertext was destroyed on `{key_destroyed_at}`.

### Interaction with backups

| Question | Answer |
|---|---|
| Are backups rewritten to remove a tenant? | **No.** Physical backups are per-cluster and immutable. Rewriting them would break PITR for every other tenant on the cluster |
| How is deletion then effective? | Crypto-shredding. `regulated` data is field-encrypted under the per-tenant DEK ([19 §3](./19-data-protection-and-compliance.md)); destroying the DEK makes backup ciphertext undecryptable |
| What about non-encrypted `internal` columns in backups? | They age out with the backup retention window (`backup_residual_until`, default **35 days** — [20 §6](./20-reliability-dr-and-slos.md)) and are stated on the certificate |
| Legal hold | `legal_hold = true` blocks the whole offboarding operation at step 1 with **409** `tenant_legal_hold` |

---

## 6. Registry resolution and caching

Tenant resolution is on **every** request. It must be fast, it must not be an enumeration oracle, and it must not turn a control-plane blip into a fleet outage.

### Cache layout

| Cache | Key | Value | TTL |
|---|---|---|---|
| L1 (process) | `tenant:key:{key}` / `tenant:host:{host}` | Resolved record (id, key, status, cluster, region, `database_reference`, `schema_version`, `tier`) | **30 s** |
| L1 negative | same key space | `MISS` sentinel | **60 s** |
| L2 (Redis, shared) | `tenant:v{gen}:key:{key}` | Same record | **300 s** |
| L2 negative | same | `MISS` sentinel | **300 s** |

**Decided:** negative entries have a **longer** TTL than positive ones. Unknown keys are the enumeration and amplification vector — an attacker iterating keys must hit the cache, not the control-plane database. Positive entries stay short so a suspension propagates quickly.

### Rules

1. **Single-flight.** Concurrent misses for one key collapse into one control-plane query per process.
2. **Explicit invalidation.** Every lifecycle write publishes `tenant.invalidated:{key}` on Redis pub/sub; subscribers drop L1 and L2 entries. TTL is the backstop, pub/sub is the fast path. Target propagation: **< 2 s**; guaranteed: ≤ L1 TTL after L2 delete.
3. **Generation bump.** `tenant:v{gen}` lets a control-plane schema change or a mass correction invalidate everything with one counter.
4. **Never cache the password.** The cache holds `database_reference`; the secret-store lookup has its own cache (TTL **600 s**, invalidated by credential rotation — [19 §6](./19-data-protection-and-compliance.md)).
5. **No unbounded growth.** L1 is an LRU capped at **10 000** entries (positive + negative) per process.
6. **Cost parity.** The negative path performs the same work as the positive path up to the response, so a 404 for "never existed" and a 404 for "purged" are not separable by timing.
7. Unknown-key resolution failures are rate-limited per source IP (**60/min**) and counted as `tenant_resolution_miss_total{reason}` — a spike is an enumeration alert ([20 §3](./20-reliability-dr-and-slos.md)).

### Control plane unavailable — degraded mode (Decided: fail closed for the unknown)

| Situation | Behavior |
|---|---|
| Cache hit (positive), control plane down | **Serve.** Extend the entry up to `stale_max` = **15 minutes** past TTL, mark the span `tenant.resolution=stale` |
| Cache hit older than `stale_max` | **503** `control_plane_unavailable`, `Retry-After: 30` |
| Cache hit (negative), control plane down | **404**, unchanged |
| Cache **miss**, control plane down | **503** `control_plane_unavailable`. Never guess, never fall back to "assume active" |
| Any lifecycle write | **503**. Provision, suspend, retire, purge all refuse |
| Fleet migration runner | Refuses to start; an in-flight run stops claiming new tenants ([17 §5](./17-tenant-fleet-data-access.md)) |

**Why fail-closed on miss:** serving an unresolvable key would mean choosing a database without authority. The failure mode of fail-open is cross-tenant data exposure; the failure mode of fail-closed is a 503 for tenants that were not already warm. Already-warm tenants keep serving, which is the large majority during a short control-plane outage.

A single failing *tenant* database never affects readiness — that is [20 §5](./20-reliability-dr-and-slos.md).

---

## 7. Control-plane HA expectations

| Expectation | Target |
|---|---|
| Topology | Primary + synchronous standby in a second availability zone; ≥ 1 async read replica per region |
| Read path | Tenant resolution reads a **replica** by default and tolerates replica lag up to 5 s; lifecycle writes and post-write reads go to the primary (read-your-writes by routing the writer's next read to the primary) |
| Availability SLO | **99.95 %** — stricter than `api` itself, because every host depends on it ([20 §2](./20-reliability-dr-and-slos.md)) |
| Failover | Automatic, target < 60 s; resolution rides it out on cached entries (§6) |
| Blast radius | Control plane is **one database per region**, not global. A region's control plane serves only that region's tenants ([18 §5](./18-tenant-placement-residency-and-cost.md)) |
| Size | Routing metadata only; expected well under 10 GB at 5 000 tenants ([016](../Decisions/016-tenant-placement-and-fleet-scale.md)) |
| Backup | Continuous WAL archiving; RPO ≤ 1 min, RTO ≤ 30 min ([20 §9](./20-reliability-dr-and-slos.md)) |
| Access | Only `api` (read), `bff` (read), the provisioner, the fleet runner, and the dispatcher's tenant-assignment query. No module code queries it directly |
| Change control | Control-plane schema changes follow expand/contract like any other ([22 §2](./22-release-and-change-management.md)) |

---

## 8. Admin-web screens owned by this capability

Built with the design system in [11](./11-frontend-architecture.md)–[14](./14-design-system-and-quality.md); gated by platform-operator functionality codes, **not** tenant RBAC.

| Screen | Content | Functionality code |
|---|---|---|
| Tenant list | Server-paged grid: key, name, status, tier, cluster, region, `schema_version`, `migration_state`; facets on status/cluster/region | `platform.tenants` (Read) |
| Tenant detail | Identity, placement, lifecycle timeline from `tenant_lifecycle_event`, hosts, entitlements, open operations | `platform.tenants` (Read) |
| Provision wizard | Key, display name, region, tier, plan, first-admin email; shows chosen cluster and placement reason before submit | `platform.tenants` (Write) |
| Suspend / resume dialog | Reason code (required), note, session-revocation warning, effective-within statement | `platform.tenants.lifecycle` (Write) |
| Retire & purge | Export status, `purge_after` countdown, legal-hold banner, second-approver step, certificate download | `platform.tenants.offboard` (Write) |
| Host mapping | Add host, DNS-TXT verification state, unverified hosts shown as non-routing | `platform.tenants` (Write) |
| Support clone | Consent/ticket capture, masking summary, TTL, active clones with countdown | `platform.tenants.support_clone` (Write) |
| Operations tray | Live `tenant_operation` progress for provision/export/purge/move/migrate | `platform.operations` (Read) |

Fleet migration status ([17 §9](./17-tenant-fleet-data-access.md)) and cluster/placement screens ([18 §7](./18-tenant-placement-residency-and-cost.md)) are separate surfaces that link to tenant detail.

---

## 9. Self-service onboarding and trial provisioning — **Good**

Not required for the base launch ([10](./10-base-capability-matrix.md)). Recorded so the schema does not have to change later.

| Item | Intended shape |
|---|---|
| Sign-up | Public, heavily rate-limited, email-verified, bot-challenged; creates a `provisioning` tenant on the `trial` tier |
| Key choice | Customer proposes, platform validates and reserves; a reserved-word list blocks `admin`, `api`, `www`, `support`, `status` |
| Cold start | Provision must complete in < 60 s or the UI shows an async "we'll email you" path; trials go to pre-warmed clusters ([18 §3](./18-tenant-placement-residency-and-cost.md)) |
| Trial end | `trial_ends_at` reached → `suspended` with `reason_code = trial_expired` (so the §2 403 explains it), then `retired` after 30 days, then purged |
| Abuse controls | Per-IP and per-email-domain caps, lower entitlements, no custom hosts, no webhooks to arbitrary URLs until converted |
| Conversion | Tier change + plan change + placement re-evaluation ([18 §4](./18-tenant-placement-residency-and-cost.md)) — never a new tenant |

Until this is built, provisioning is operator-only through §4.

---

## 10. Open items

| Item | Recommended default until decided |
|---|---|
| Tenant key format allowing a customer-chosen vanity subdomain separate from the storage key | Keep one key for everything; vanity hosts live in `tenant_host` |
| Whether `suspended` should still allow read-only access for data export by the tenant's own admin | **No** — export runs through the operator API (§4). Revisit if self-service offboarding becomes a requirement |
| Retire grace window per tier or per contract | Single 30-day default stored per row |
| Second-approver for suspend (not just purge) | Single approver for suspend; it is reversible |

---

## Neighbor

- Platform rules: [01](./01-platform-architecture.md)
- Registry columns and tenant DDL: [05](./05-data-model-and-schema.md)
- Fleet engines, migrations, definition sync: [17](./17-tenant-fleet-data-access.md)
- Placement, residency, cost: [18](./18-tenant-placement-residency-and-cost.md)
- Erasure, keys, audit integrity: [19](./19-data-protection-and-compliance.md)
