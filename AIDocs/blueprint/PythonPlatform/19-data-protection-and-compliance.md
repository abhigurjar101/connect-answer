# 19 — Data protection and compliance

**Status: Decided** (2026-11-17).  
Rules: [01 §8](./01-platform-architecture.md), [01 §10](./01-platform-architecture.md). RBAC: [09](./09-security-and-rbac.md). Offboarding: [16 §5](./16-tenant-lifecycle-and-control-plane.md). Residency: [18 §5](./18-tenant-placement-residency-and-cost.md). Auth server: [015](../Decisions/015-authorization-server-choice.md).

This document owns **classification, keys, audit integrity, outbound HTTP safety, and the privacy clock**. It does not restate tenancy or RBAC rules. Nothing is built yet.

---

## 1. Classification tiers

Every column, storage object, log field, message payload, and API response field belongs to exactly one tier. The tier is declared in the module's data contract and is the input to every other rule in this document.

| Tier | Examples | In tenant DB | Field-encrypted | Allowed in logs/traces | Allowed in metrics | Allowed in message/job payload | Allowed in cache key | Export on DSAR | Retention default |
|---|---|---|---|---|---|---|---|---|---|
| **public** | Locale codes, country list, `type_ref` labels, OpenAPI | yes | no | yes | yes | yes | yes | n/a | indefinite |
| **internal** | Entity ids, `auth_functionality.code`, status enums, timestamps, counts, correlation ids | yes | no | yes | yes (bounded cardinality only — [17 §8.2](./17-tenant-fleet-data-access.md)) | yes (ids/codes only) | yes | yes | per table |
| **confidential** | User name, email, phone, address, document file names, free-text notes, IP addresses, audit `detail` values | yes | optional | **field names only, never values** | **no** | **no** (send ids) | **no** (hash if a key must be derived) | yes | per §12 |
| **regulated** | Patient identifiers, clinical content, government ids, financial account numbers, biometric/MFA secrets, OCR text of a regulated document | yes, **encrypted** | **required** | **no** (not even redacted shape) | no | no | no | yes, under identity verification | per §12, legal-hold aware |

### Handling rules per tier

| Rule | confidential | regulated |
|---|---|---|
| Transport | TLS 1.2+ (1.3 preferred) everywhere, including inside the cluster | same |
| At rest | Volume/managed encryption (§3) | Volume encryption **plus** field encryption (§3.3) |
| Error bodies | Never echoed ([01 §7](./01-platform-architecture.md)) | Never |
| SQL logging | `echo=False`; slow-query logs capture the **normalized** statement, never bound parameters | Same, and parameter capture is disabled at the Postgres role (`log_statement = 'none'`) |
| Intelligence worker | Allowed as a storage key reference; the worker returns metadata only ([01 §1](./01-platform-architecture.md)) | Same, and the staged file is deleted after the job completes |
| Analytics pipeline | Excluded from event payloads ([18 §6.1](./18-tenant-placement-residency-and-cost.md)) | Excluded |
| Support clone | Masked ([16 §4.1](./16-tenant-lifecycle-and-control-plane.md)) | Dropped, not masked |
| Backup | Ciphertext at rest | Ciphertext at rest **and** at field level, which is what makes §5 work |

**Decided:** anything that is not explicitly classified defaults to **confidential**. The failure mode of guessing low is a breach; the failure mode of guessing high is an inconvenience.

Enforcement: a contract test walks the SQLAlchemy mappings and fails the build on a column with no classification annotation; the telemetry redaction backstop drops any attribute whose declared tier is confidential or regulated ([20 §3.2](./20-reliability-dr-and-slos.md)).

---

## 2. The never-store list (restated once, binding everywhere)

Prompts, model completions, OCR text of a regulated document, OTP codes, access/refresh tokens, raw reset or invite tokens, passwords, and private keys are never written to logs, traces, metrics, cache keys, message payloads, job payloads, audit `detail`, error bodies, analytics events, or AI requests — in any tier, in any environment ([01 §15](./01-platform-architecture.md)).

---

## 3. What is encrypted, where

### 3.1 At rest

| Layer | Mechanism | Key owner |
|---|---|---|
| Postgres data volumes and snapshots | Managed/volume encryption (TDE-equivalent) with a customer-managed KMS key per **region** | Platform KMS (§4) |
| Backups and WAL archive | Server-side encryption with the same regional KMS key; the backup tool's own encryption is **also** enabled so an object-store misconfiguration is not a single point of failure | Platform KMS |
| Object storage (documents, exports, OCR staging) | SSE-KMS per bucket, bucket versioning on, public access blocked at the account level | Platform KMS |
| Valkey | Encryption at rest enabled; **no confidential or regulated values cached** (§1), so the blast radius is ids and codes | Managed |
| Broker (RabbitMQ) | Encryption at rest; payloads are ids and codes only ([01 §9](./01-platform-architecture.md)) | Managed |
| Secret store | The store's own HSM-backed encryption | Secret store |
| Regulated **fields** inside the tenant DB | Application-level AEAD (§3.3) | Per-tenant DEK (§4) |

Volume encryption protects against a stolen disk. It does **not** protect against a compromised application, an over-privileged operator, or a restored backup — which is why regulated fields get §3.3 on top.

### 3.2 In transit

| Hop | Requirement |
|---|---|
| Browser/mobile → ingress | TLS 1.2+ (1.3 preferred), HSTS with `max-age=31536000; includeSubDomains; preload`, no mixed content |
| Ingress → `api`/`bff` | TLS or an attested mesh (mTLS) |
| `api`/workers → PgBouncer → Postgres | **`sslmode=verify-full`**, both hops. Pinned CA bundle mounted into the image, `ssl=` context passed to asyncpg ([17 §3.1](./17-tenant-fleet-data-access.md)). `verify-ca` is not sufficient — it does not check the hostname, so it does not stop a redirected connection |
| App → Redis / RabbitMQ / object storage | TLS, certificate verification on |
| App → intelligence worker | mTLS (§11) |
| App → external integrations and webhooks | HTTPS only, verification on, through the egress guard (§9) |
| Any internal hop | Plaintext inside the cluster is **not** accepted as "trusted network" |

```python
ssl_ctx = ssl.create_default_context(cafile=settings.pg_ca_bundle)
ssl_ctx.check_hostname = True
ssl_ctx.verify_mode = ssl.CERT_REQUIRED
ssl_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
```

### 3.3 Field-level encryption for regulated data

| Decision | Value |
|---|---|
| Algorithm | **AES-256-GCM** (AEAD) |
| Key | A field key derived from the tenant DEK (§4) |
| AAD | `tenant_id ‖ table ‖ column ‖ row_id` — binds the ciphertext to its location, so a copied cell will not decrypt elsewhere |
| Storage | `BYTEA` column holding `version ‖ key_id ‖ nonce(12) ‖ ciphertext ‖ tag(16)` |
| Nonce | Random per write, never reused for a key |
| Where it runs | In the persistence adapter as a SQLAlchemy `TypeDecorator`, so services handle plaintext and cannot forget |
| Searchability | GCM is non-deterministic, so encrypted columns are **not** searchable or indexable |
| Exact-match lookup | A **blind index**: `left(HMAC-SHA256(tenant_blind_index_key, normalize(value)), 16)` stored in a sibling `*_bidx BYTEA` column with a plain B-tree index. Supports equality only — never ranges, never prefix, never sort |
| Blind-index trade-off | It leaks equality (identical values produce identical hashes). Acceptable for lookups like a national identifier; **not** acceptable for low-entropy values such as a date of birth or a gender code, where a per-tenant key does not prevent a dictionary attack. Those stay unsearchable |
| Deterministic encryption | **Not used.** Where equality is needed, blind indexes give the same capability with a clearer leak profile |
| Fallback | A decryption failure is an error, never a silent null |

---

## 4. Key hierarchy

```text
Cloud KMS root CMK  (per region, HSM-backed, non-exportable)
   │  wraps
   ├─► Platform infrastructure keys      (volumes, backups, buckets)
   │
   └─► Tenant DEK  (one per tenant, 256-bit, generated at provision)
          │  HKDF-SHA256(dek, salt=tenant_id, info="<purpose>")
          ├─► field key    info = "field:v1"           → §3.3 AEAD
          ├─► blind index  info = "bidx:v1"            → §3.3 HMAC
          ├─► storage key  info = "storage:v1"         → client-side envelope for regulated documents
          └─► export key   info = "export:v1"          → offboarding bundle (16 §5)
```

| Property | Decision |
|---|---|
| Root CMK | Per **region**, never leaves the region, never exported, rotated by the KMS on its own schedule (annual) |
| Tenant DEK storage | **Wrapped** by the root CMK and stored in the secret store at `kv/tenants/{key}/dek`; a handle (`key_material_id`) is on `tenant_registry` ([16 §3](./16-tenant-lifecycle-and-control-plane.md)). The plaintext DEK exists only in process memory |
| DEK cache | In-process, TTL **600 s**, capped LRU, cleared on rotation or tenant invalidation. Never written to disk, never in a core dump (`PR_SET_DUMPABLE` off / core dumps disabled on the host) |
| Derived keys | Never stored. Derived on use from the DEK |
| Key ids | Every ciphertext carries `key_id` so two DEK versions can coexist during rotation |
| Separation | The DEK for tenant A is unreachable from tenant B's request path — the DEK is fetched by the same resolved tenant context that chose the database |

### Rotation

| Key | Cadence | Method | Re-encryption required | Blast radius if compromised |
|---|---|---|---|---|
| Root CMK | Annual, or on incident | KMS rotation; previous versions retained for unwrap | **No** — only re-wrap the DEKs | Everything in the region |
| Tenant DEK | **Annual**, or on tenant request, or on incident | New version `v+1`; new writes use `v+1`; a background re-encryption job rewrites existing ciphertext tenant-by-tenant through the fleet runner ([17 §5.3](./17-tenant-fleet-data-access.md)); old version retained until the job completes, then destroyed | Yes, lazily | One tenant |
| Field / blind-index keys | Follow the DEK | Derived — nothing separate to rotate. A blind-index key change requires recomputing the `*_bidx` columns, which is part of the same re-encryption job | — | One tenant |
| Infrastructure keys (volumes, buckets) | Per provider default | Managed | No | One region's storage layer |
| Tenant DB credentials | **90 days** | §6 | — | One tenant's database |
| JWKS signing keys | **90 days** | §7 | — | Token forgery until revoked |
| Webhook HMAC secrets | **180 days**, or on tenant request | §10 | — | One endpoint |
| Internal service credentials (mTLS certs) | **30 days**, automated | Mesh/SPIFFE issuance | — | One service identity |

A rotation that cannot be completed is an incident, not a backlog item: `key_rotation_overdue{key_type}` alerts at 110 % of the cadence ([20 §4](./20-reliability-dr-and-slos.md)).

---

## 5. Crypto-shredding and BYOK

### 5.1 Crypto-shredding is the erasure mechanism

**Decided:** erasure of regulated data — for offboarding ([16 §5](./16-tenant-lifecycle-and-control-plane.md)) and for a DSAR erasure request (§12) — is performed by **destroying keys**, not by hoping every copy can be found.

| Scope | Key destroyed | Effect |
|---|---|---|
| Whole tenant (offboard) | The tenant DEK and all its wrapped copies and versions | Every regulated field in the live database, in every backup, in every export, and in any stray copy becomes undecryptable immediately |
| One data subject (DSAR erasure) | No key destruction — a per-subject key would mean a key per patient, which is unmanageable at this scale | Live rows are hard-deleted or tombstoned; backup residue is handled by the §12 retention clock |

| Rule | Detail |
|---|---|
| Precondition | Regulated data **must** be field-encrypted (§3.3). A regulated column that is plaintext defeats shredding entirely — this is why §1's classification test is a build gate, not a guideline |
| Destruction | Delete the wrapped DEK from the secret store **and** all its versions, then schedule destruction of any KMS-held material. Record `key_destroyed_at` on the deletion certificate |
| Verification | After destruction, an attempt to unwrap the handle must fail. The purge operation asserts it |
| Irreversibility | There is no recovery. Hence the two-person approval and the 30-day grace window in [16 §1](./16-tenant-lifecycle-and-control-plane.md) |
| What survives | `internal`-tier data in backups until the retention window expires; `tenant_lifecycle_event` and the deletion certificate (deliberately, as evidence) |

### 5.2 BYOK / CMK — **Open**

| Option | Assessment |
|---|---|
| Platform-managed KMS with a per-tenant DEK (§4) | **Recommended default.** Gives crypto-shredding, per-tenant blast radius, and no customer-availability coupling |
| Customer-managed key in the **platform's** KMS account (CMK) | Modest extra assurance; key policy is still platform-controlled |
| True BYOK: the customer's own KMS key, revocable by the customer | Strongest customer control. Cost: a tenant can make its own data unreadable by revoking, which is a support and SLA problem; every DEK unwrap becomes a cross-account KMS call needing caching, failure handling, and an availability dependency on the customer's cloud account |

**Recommended default until decided:** platform-managed KMS for all tiers; offer true BYOK **only** on the `dedicated` tier ([18 §4](./18-tenant-placement-residency-and-cost.md)), where the tenant already has its own cluster, and write the revocation consequence into the contract. The key hierarchy in §4 is designed so that swapping the root wrapping key for a customer key is a configuration change at one level, not a redesign.

Reversal trigger: the first enterprise or public-sector deal that makes BYOK a hard requirement.

---

## 6. Tenant database credential rotation across the fleet

Rotating 1 000 database passwords must not require a deploy or a window.

**Decided:** PgBouncer uses `auth_query` against the tenant database rather than a static `userlist.txt`, so the pooler learns a new password automatically. That removes the hardest part of the problem.

Per-tenant procedure, run by the fleet runner with the same batching and concurrency as a migration ([17 §5.3](./17-tenant-fleet-data-access.md)):

| Step | Action |
|---|---|
| 1 | Generate a new 32-byte random password |
| 2 | `ALTER ROLE t_{key}_app WITH PASSWORD '<new>'` on the tenant database (direct DSN). Existing sessions are unaffected — Postgres does not re-authenticate live connections |
| 3 | Write the new value to the secret store as a **new version** at `kv/tenants/{key}/db`; keep the previous version for 24 h |
| 4 | Bump `credential_generation` in the control plane for that tenant and publish `tenant.invalidated:{key}` |
| 5 | Every host's engine cache drains and disposes engines whose `credential_generation` is stale ([17 §1](./17-tenant-fleet-data-access.md)); the next request creates an engine with the new secret |
| 6 | PgBouncer's `auth_query` cache expires (`auth_query_cache` ≤ 60 s) and it authenticates new server connections with the new password |
| 7 | Verify: a synthetic connection with the new secret succeeds; a connection with the old one fails. Record `last_credential_rotation_at` |
| 8 | After 24 h, delete the old secret version |

| Rule | Value |
|---|---|
| Cadence | 90 days, plus on demand after any suspected exposure |
| Downtime | **Zero.** No in-flight transaction is interrupted; at most one engine cold start per tenant per process ([17 §1](./17-tenant-fleet-data-access.md)) |
| Failure | Rotation for a tenant fails → quarantine that tenant's rotation, keep the old credential valid, alert. Never leave a tenant with a secret the database does not accept |
| Separate roles | Each tenant database has `t_{key}_app` (DML), `t_{key}_migrate` (DDL, used only by the runner), `t_{key}_audit_retention` (§8), and a read-only `t_{key}_ro`. They rotate independently |
| Superuser | No application path ever uses a superuser role |

---

## 7. JWKS signing-key rotation

Protocol details and the issuer model are pinned in [015](../Decisions/015-authorization-server-choice.md); the operational timeline is here.

| Phase | Duration | State |
|---|---|---|
| **Publish** | T₀ | New key generated in the HSM/KMS, published in the JWKS with its `kid`. **Not yet signing.** Resource servers that refresh their JWKS now learn it before they ever see a token signed with it |
| **Propagate** | T₀ → T₀ + **30 min** | Must exceed the longest JWKS cache TTL (**300 s**) with a wide margin, so no validator is surprised |
| **Activate** | T₀ + 30 min | New key becomes the active signing key. Old key stays in the JWKS |
| **Dual-validation window** | Activate → Activate + **24 h** | Both keys validate. The window must exceed the longest-lived token signed by the old key: access tokens 15 min, ID tokens 60 min, back-channel logout tokens 5 min — 24 h is generous on purpose, because a stuck validator cache is the common failure |
| **Retire** | Activate + 24 h | Old key removed from the JWKS |
| **Destroy** | Retire + **30 days** | Key material destroyed. The delay exists for forensic verification of historical tokens |

| Rule | Value |
|---|---|
| Key type | **EC P-256 (ES256)** preferred; RS256 supported for clients that cannot do EC. Keys are generated in and never leave the KMS/HSM |
| `kid` | Required in every token header; a token with no `kid` or an unknown `kid` is rejected |
| Validator cache | JWKS cached **300 s**. An unknown `kid` triggers one forced refresh, **rate-limited to 1 per minute per issuer**, so a forged-`kid` flood cannot become a self-inflicted DoS on the authorization server |
| Emergency rotation | Compromise → publish + activate immediately, retire the old key immediately, and **revoke all refresh tokens** for the affected issuer. Accept that live access tokens become invalid; that is the point |
| Automation | Scheduled job on a 90-day cadence; the phases above are states on a rotation record so a half-finished rotation is visible and resumable |
| Alerting | `jwks_active_key_age_days` > 100 pages; `jwt_unknown_kid_total` spike alerts |

---

## 8. Audit integrity

An audit trail that the application can rewrite proves nothing. `audit_entry` ([05 §8](./05-data-model-and-schema.md)) is treated as evidence.

### 8.1 Append-only grants

```sql
-- in every tenant database
REVOKE ALL ON audit_entry FROM PUBLIC;
GRANT INSERT, SELECT ON audit_entry TO t_acme_app;        -- no UPDATE, no DELETE, no TRUNCATE
GRANT SELECT, DELETE ON audit_entry TO t_acme_audit_retention;
REVOKE TRUNCATE ON audit_entry FROM t_acme_app, t_acme_audit_retention;

-- A trigger, not a RULE: `DO INSTEAD NOTHING` would turn an UPDATE into a silent
-- no-op (also for the table owner). The trigger makes every attempt a hard error.
CREATE FUNCTION audit_entry_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' AND current_user = 't_acme_audit_retention' THEN
    RETURN OLD;  -- retention role only; normal retention uses DETACH PARTITION (§8.5)
  END IF;
  RAISE EXCEPTION 'audit_entry is append-only (% refused)', TG_OP
    USING ERRCODE = 'insufficient_privilege';
END $$;

CREATE TRIGGER audit_entry_no_update_delete
  BEFORE UPDATE OR DELETE ON audit_entry
  FOR EACH ROW EXECUTE FUNCTION audit_entry_append_only();
```

| Rule | Detail |
|---|---|
| Application role | `INSERT` + `SELECT` only. A code path that tries to update an audit row fails with a privilege error, which is the desired outcome |
| Partitions | Grants are applied to each monthly partition by the fleet runner as partitions are created ([17 §5.3](./17-tenant-fleet-data-access.md)); a new partition without grants is a gap, so the runner asserts them |
| Retention role | A **separate** role used by nothing but the retention job (§8.5) |
| Migration role | `t_{key}_migrate` can alter the table; migrations touching `audit_entry` require a second reviewer ([22 §2](./22-release-and-change-management.md)) |

### 8.2 Per-tenant hash chain

Columns added to `audit_entry`: `chain_seq BIGINT`, `prev_hash BYTEA(32)`, `entry_hash BYTEA(32)`.

```text
entry_hash = SHA256( canonical_json({
    chain_seq, occurred_at (RFC3339 UTC, µs),
    actor_user_id, actor_type, action, resource_type, resource_id,
    outcome, correlation_id,
    detail_hash = SHA256(canonical_json(detail))
}) ‖ prev_hash )
```

| Rule | Detail |
|---|---|
| Canonicalization | Sorted keys, no insignificant whitespace, UTF-8, explicit null handling. Two implementations must agree byte-for-byte or verification is meaningless |
| `detail_hash`, not `detail` | The chain covers the detail **content** without the verifier needing to read it (`detail` is confidential — §1) |
| Serialization | `chain_seq` comes from a per-tenant sequence; the chain append takes `pg_advisory_xact_lock(hashtext('audit_chain'))` inside the inserting transaction. Transaction-scoped so it is safe under PgBouncer transaction pooling ([17 §4.2](./17-tenant-fleet-data-access.md)) |
| Throughput | The lock serializes audit appends per tenant. Measured ceiling must be ≥ 500 appends/s per tenant; above that, audit writes batch through the outbox and a single chain writer drains them |
| Genesis | `chain_seq = 0` with `prev_hash` = 32 zero bytes, written at provision |
| Gaps | A missing `chain_seq` is a tamper signal even if every present row verifies |

### 8.3 Signed checkpoints

Because the chain is computed by the application, an attacker with full database **and** application control could rewrite both. Checkpoints anchor it outside.

| Rule | Value |
|---|---|
| Trigger | Every **10 000** entries or every **15 minutes**, whichever first |
| Content | `tenant_id`, `chain_seq_from`, `chain_seq_to`, `entry_hash` at `chain_seq_to`, `entry_count`, `checkpoint_time` |
| Signature | Asymmetric **KMS** key (ES256) that the application can use to **sign** but never to read or export; a distinct key from the JWT signing key (§7) |
| Storage | `audit_checkpoint` in the tenant DB **and** streamed to the external sink (§8.4) |
| Verification value | A rewritten history cannot produce a matching signed checkpoint without the KMS key, and the externally stored copy cannot be edited at all |

### 8.4 Streaming export to an immutable sink

| Rule | Value |
|---|---|
| Sink | Object storage with **Object Lock in compliance mode** (WORM); retention equals the audit retention period; no role, including the platform's own administrators, can delete before expiry |
| Transport | The audit writer emits to the outbox; a dedicated exporter batches to the sink. At-least-once, deduped by `(tenant_id, chain_seq)` |
| Format | NDJSON, one object per tenant per hour, named `{region}/{tenant_key}/{yyyy}/{MM}/{dd}/{HH}.ndjson`, plus the checkpoint objects |
| Encryption | SSE-KMS; regulated values inside `detail` are already excluded by §1, so the export is confidential-tier at worst |
| Residency | Sink bucket is in the tenant's region ([18 §5](./18-tenant-placement-residency-and-cost.md)) |
| Lag SLO | p99 < 5 minutes; `audit_export_lag_seconds` alerts at 15 minutes ([20 §4](./20-reliability-dr-and-slos.md)) |
| Failure | Export failure never blocks the business transaction; it raises an alert and the backlog drains. Sustained failure > 1 h is **P2** |

### 8.5 Retention purge

| Rule | Detail |
|---|---|
| Who | The `t_{key}_audit_retention` role only, from a scheduled job — never from a request path, never from a human session |
| How | `DETACH PARTITION` + `DROP TABLE` on monthly partitions past retention ([05 §2](./05-data-model-and-schema.md)); never a row-level `DELETE` |
| Precondition | The partition's entries exist in the external sink and are covered by a verified checkpoint, and the tenant has no `legal_hold` ([16 §3](./16-tenant-lifecycle-and-control-plane.md)) |
| Its own trail | Every purge writes to `audit_admin_trail` in the **Platform DB** — deliberately outside the tenant database, so "who deleted the audit" is not stored in the thing that was deleted. Columns: `id`, `tenant_id`, `partition_name`, `chain_seq_from`, `chain_seq_to`, `row_count`, `sink_object_keys`, `executed_by`, `executed_at`, `checkpoint_verified` |
| Retention of the trail | 10 years, append-only, replicated to the immutable sink |

### 8.6 Verification job

| Rule | Value |
|---|---|
| Cadence | Daily per tenant, through the fleet runner with the same concurrency limits |
| Scope | Re-verify the **last 7 days** of the chain link by link, plus **all** checkpoint signatures, plus a random 1 % sample of older entries against the sink copy |
| Weekly | Full-chain verification for a rotating 1/7th of the fleet, so every tenant is fully verified monthly |
| Failure | Chain break, hash mismatch, missing `chain_seq`, or checkpoint-signature failure → **P1 security incident**, the tenant is flagged in admin-web, and the verification result is itself written to `audit_admin_trail` |
| Metric | `audit_chain_verified_at_age_hours`, `audit_chain_failures_total` (no tenant label — [17 §8.2](./17-tenant-fleet-data-access.md)) |
| Reporting | A monthly signed verification report per tenant is available for the tenant's own auditors |

---

## 9. Outbound HTTP safety (SSRF)

Applies to every request where **any** part of the URL originates from tenant input: webhook endpoints, the integration registry, document fetch-by-URL, OIDC discovery for a tenant-configured external IdP, avatar import, and any provider base URL a tenant can configure.

### 9.1 Two layers, both required

**Layer 1 — egress proxy (Decided).** Hosts that make tenant-directed outbound calls run in a namespace whose `NetworkPolicy` permits egress **only** to an explicit forward proxy. The proxy enforces scheme, port, and destination policy and is the backstop if application code is bypassed or buggy.

**Layer 2 — in-process guard.** A shared `httpx` transport used by every tenant-directed client, so a new integration cannot opt out by accident.

### 9.2 The guard, in order

```text
1. Parse URL.  Scheme must be in {https}            (http allowed in Development only)
2. Port must be in {443}                            (80, 8080 allowed in Development only)
3. Reject userinfo in the URL (user:pass@host)
4. Reject hostnames that are already IP literals in a denied range
5. Resolve DNS → collect **all** A and AAAA records
6. Evaluate EVERY resolved address against the denylist (below).
   One denied address denies the request — not "the first one is fine"
7. Pin the connection: connect to the VALIDATED IP, pass the original
   hostname for TLS SNI and the Host header
8. Disable redirect following entirely (follow_redirects=False)
9. Apply caps: connect 3 s, read 10 s, total 15 s, response ≤ 1 MiB,
   request body ≤ 256 KiB
10. Strip inbound-origin headers; never forward Authorization,
    cookies, or platform tokens to a tenant-supplied URL
```

**Step 7 is what makes it DNS-rebinding safe.** Validating a hostname and then handing the hostname to the HTTP client lets the attacker's DNS return a public address for the validation lookup and `169.254.169.254` for the connection lookup. Connecting to the address that was actually validated closes that window. Re-resolution on a retry must re-run steps 5–7.

**Step 8 matters just as much:** an allowed public endpoint returning `302 → http://169.254.169.254/latest/meta-data/` defeats every pre-flight check. Redirects are disabled, not validated. If an integration genuinely needs one hop, the service records the `Location` and the next call re-enters the guard from step 1, with a maximum of **2** such hops.

### 9.3 Denylist (evaluated after resolution)

| Family | Ranges |
|---|---|
| IPv4 | `0.0.0.0/8`, `10.0.0.0/8`, `100.64.0.0/10`, `127.0.0.0/8`, `169.254.0.0/16` (incl. `169.254.169.254`), `172.16.0.0/12`, `192.0.0.0/24`, `192.0.2.0/24`, `192.168.0.0/16`, `198.18.0.0/15`, `198.51.100.0/24`, `203.0.113.0/24`, `224.0.0.0/4`, `240.0.0.0/4`, `255.255.255.255/32` |
| IPv6 | `::/128`, `::1/128`, `::ffff:0:0/96` (IPv4-mapped — **unmap and re-check**), `64:ff9b::/96` (NAT64), `100::/64`, `2001:db8::/32`, `fc00::/7`, `fe80::/10`, `ff00::/8` |
| Cloud metadata | `169.254.169.254`, `fd00:ec2::254`, `metadata.google.internal`, `100.100.100.200` |
| Platform-internal | The cluster's pod and service CIDRs, the Postgres and PgBouncer subnets, the broker and cache subnets, the control-plane subnet |

Allowlist mode is available per tenant or per integration (`allowed_hosts`) and is **required** for the `dedicated` tier and for anything classified regulated.

### 9.4 Enforcement

A single `SafeAsyncTransport` in `packages/infrastructure`; an import-linter contract forbids constructing `httpx.AsyncClient` outside the shared factory in module and integration packages; tests cover rebinding (a resolver returning a public then a private address), IPv4-mapped IPv6 bypass, a redirect to metadata, an oversized response, and a userinfo URL.

---

## 10. Webhook governance

Beyond SSRF, an outbound webhook system is a way for one tenant to aim platform traffic at a third party and a way for a dead endpoint to consume the fleet's delivery capacity.

| Control | Decision |
|---|---|
| **Ownership verification** | Before an endpoint is enabled, the platform `POST`s a challenge `{"type":"endpoint.verification","challenge":"<nonce>"}`; the endpoint must echo the nonce within **10 s** with `200`. For a domain not already verified for the tenant, a **DNS TXT** record `_ng-webhook.<domain> = ng-verify=<token>` is required as well. An unverified endpoint is stored but never delivered to |
| **Signature** | `X-NextGen-Signature: t=<unix>,v1=<hex>` where `v1 = HMAC-SHA256(secret, f"{t}.{raw_body}")`. The timestamp is inside the MAC, so it cannot be altered |
| **Replay window** | Receivers must reject `abs(now - t) > 300 s` and dedupe on `X-NextGen-Delivery-Id`. Documented in the integration guide; the platform's own inbound receiver enforces it |
| **Dual-secret rotation** | Two secrets may be active. Rotation: add secret B → sign with **both** (`v1=` for A, `v1=` repeated for B; receivers accept if **any** matches) for **7 days** → promote B → remove A. The tenant rotates without a coordinated cutover |
| **Secret storage** | Secrets are generated by the platform, shown **once**, and stored encrypted (confidential tier, §1). No endpoint to read one back |
| **Circuit breaker** (per endpoint) | Open after **10** consecutive failures **or** a 50 % failure rate over a 20-delivery window; half-open after **60 s** with 1 probe; close after 3 consecutive successes. Open-state deliveries are queued, not dropped |
| **Auto-disable** | Continuously open for **24 h** → endpoint disabled, tenant admins notified in-app and by email, pending deliveries retained for the retention period |
| **Retry budget** | Max **8** attempts, exponential back-off with jitter: 10 s, 30 s, 2 m, 10 m, 30 m, 2 h, 6 h, 12 h; then dead-letter. A `429`/`503` with `Retry-After` is honoured up to 6 h |
| **Concurrency caps** | **4** concurrent deliveries per endpoint, **20** per tenant, and a fleet-wide worker pool bound — one tenant's slow endpoint cannot occupy the dispatcher |
| **Payload** | Ids, codes, timestamps, and a resource URL. Never confidential or regulated values (§1) — the receiver calls back with its credentials to fetch detail |
| **Size** | Request body capped at 256 KiB; larger events carry a reference |
| **Observability** | Per-endpoint success rate, latency, breaker state, and attempt counts, with endpoint id as a **bounded** label (per-tenant top-N only — [17 §8.2](./17-tenant-fleet-data-access.md)) |
| **Admin UI** | Delivery log, redelivery, breaker state, secret rotation, verification status ([10 §5](./10-base-capability-matrix.md)) |

Inbound webhooks (`webhook_inbox`) apply the mirror image: signature verification, replay window, idempotent handling by delivery id, and a body-size cap before parsing.

---

## 11. Internal service authentication

| Rule | Decision |
|---|---|
| Intelligence worker | **mTLS** between `continuous_worker`/`scheduler` and `intelligence`, with certificates issued by the mesh or a SPIFFE-style workload identity and rotated automatically (§4). **Plus** a `NetworkPolicy` that permits ingress to `intelligence` only from those two workloads |
| Static API key | **Not sufficient on its own.** A long-lived shared key is a single secret that grants OCR over any staged file, is reused across environments, appears in config, and is rarely rotated. It is retained only as an application-layer check **behind** mTLS, and is the only mechanism in local Compose |
| Scope | The intelligence worker accepts a **storage key** plus a job id, not a file upload, and resolves the key only inside the caller's tenant prefix. It never opens a database ([17 §2.5](./17-tenant-fleet-data-access.md)) |
| Exposure | Never on public ingress ([15 §7](./15-deploy-infra-and-local-dev.md)); browsers never call it ([01 §12](./01-platform-architecture.md)) |
| Other internal hops | `bff → api`, `api → control plane`, exporters → warehouse: mTLS or a short-lived workload token (≤ 1 h), never a static shared secret |
| Egress from `intelligence` | **Denied by default.** A model worker has no reason to reach the internet; this also contains a malicious-document exploit |

---

## 12. DSAR, retention, and erasure in backups

### 12.1 DSAR SLA timers

| Stage | Internal target | Regulatory limit |
|---|---|---|
| Acknowledge receipt | **3 calendar days** | — |
| Verify requester identity | 5 days | — |
| Access / portability package delivered | **14 days** | GDPR Art. 12(3): 1 month, extendable by 2 months with notice; HIPAA §164.524: 30 days |
| Rectification applied | 14 days | 1 month |
| Erasure executed in live systems | **21 days** | 1 month |
| Closure confirmation to the subject | 30 days | 1 month |
| Extension notice (if invoked) | Before day 30, with reasons | Required |

| Rule | Detail |
|---|---|
| Clock | Starts at a **verified** request. The verification step is itself time-boxed so it cannot be used to stall |
| Tracking | A `privacy_request` row per request with state, due dates, and the timer; a scheduled job alerts the tenant's privacy owner at 50 %, 80 %, and 100 % of each target |
| Fan-out | Export and erasure traverse every module that declares a privacy contributor ([01 §11](./01-platform-architecture.md)), plus object storage, plus the analytics raw layer ([18 §6](./18-tenant-placement-residency-and-cost.md)) |
| Legal hold | `legal_hold` suspends **erasure** only; access and portability still run. The subject is told that erasure is deferred and why ([16 §3](./16-tenant-lifecycle-and-control-plane.md)) |
| Audit trail is not erased | Audit entries about the subject's actions are retained as a legal obligation; the subject is informed. `detail` already excludes regulated values (§1) |
| Tenant-controlled | The tenant is the controller; the platform is the processor. The platform provides the mechanism and the evidence, the tenant decides |

### 12.2 Retention schedule by data class

| Data | Default retention | Mechanism | Notes |
|---|---|---|---|
| `audit_entry` (tenant) | **7 years** | Partition drop (§8.5) | Configurable per tenant upward, never below the regulatory floor |
| `audit_admin_trail`, `tenant_lifecycle_event`, deletion certificates | **10 years** | Append-only | Evidence of platform actions |
| Application logs | 30 days hot, **1 year** cold | Index lifecycle | No confidential values (§1) |
| Traces | 7 days (sampled), 30 days for errors | Sampling policy | |
| Metrics | 15 months downsampled | Backend policy | |
| `outbox_message`, `inbox_message`, `idempotency_record` | 30 days after terminal state | Partition drop | |
| `user_session` | 90 days after expiry | Partition drop | |
| `webhook_delivery` | 90 days | Partition drop | |
| `notification_item` | 180 days | Partition drop | |
| Documents and their metadata | Tenant-configured; platform default **7 years** | Lifecycle + tenant policy | Legal-hold aware |
| OCR staging files | **Deleted on job completion**; hard ceiling 24 h | Scheduled sweep | |
| Analytics raw events | 13 months | Warehouse policy | |
| Published marts | 5 years | Warehouse policy | k-anonymized |
| Backups / PITR | **35 days** | Backup chain expiry ([20 §9](./20-reliability-dr-and-slos.md)) | The number quoted on deletion certificates |
| Offboarding export bundle | **7 days** download window | Object lifecycle | [16 §5](./16-tenant-lifecycle-and-control-plane.md) |

### 12.3 Erasure in backups — the stated policy

| Question | Policy |
|---|---|
| Are backups edited to remove an erased subject? | **No.** Backups are immutable, per-cluster, and shared across tenants; selective rewriting would destroy PITR integrity for every tenant on the cluster and cannot be verified |
| What happens instead | Live data is erased within the §12.1 window. Backup copies age out at the end of the **35-day** retention window. Regulated fields are additionally unreadable the moment a tenant DEK is destroyed (§5) |
| What the subject is told | A dated statement: live erasure completed on *D*; backup copies expire by *D + 35 days*; backups are encrypted, access-controlled, and used only for disaster recovery; no backup restore will reintroduce the erased data without re-running the erasure |
| If a restore does happen inside the window | The restore runbook includes a mandatory **replay of pending erasures** against the restored data before the tenant is returned to service ([20 §10](./20-reliability-dr-and-slos.md)). A restore that skips this step is a compliance incident |
| Legal basis | Recognized as proportionate under GDPR Art. 17(1) read with Recital 66 ("reasonable steps, taking account of available technology and the cost") |

---

## 13. Control map

Indicative mapping from this blueprint's controls to common frameworks. It names where evidence comes from; it is not a certification claim.

| Control | Where it lives | SOC 2 (TSC) | HIPAA Security Rule | GDPR |
|---|---|---|---|---|
| Logical tenant isolation (database-per-tenant) | [01 §5](./01-platform-architecture.md), [17](./17-tenant-fleet-data-access.md) | CC6.1 | §164.312(a)(1) Access control | Art. 32(1)(b) |
| RBAC with deny-wins and record checks | [09](./09-security-and-rbac.md) | CC6.1, CC6.3 | §164.312(a)(1), §164.308(a)(4) | Art. 32(1)(b) |
| MFA, lockout, session revocation | [01 §8](./01-platform-architecture.md), [015](../Decisions/015-authorization-server-choice.md) | CC6.1 | §164.312(d) Person authentication | Art. 32 |
| Encryption in transit (verify-full, mTLS) | §3.2 | CC6.7 | §164.312(e)(1) Transmission security | Art. 32(1)(a) |
| Encryption at rest + field-level for regulated | §3.1, §3.3 | CC6.7 | §164.312(a)(2)(iv) Encryption | Art. 32(1)(a) |
| Key management and rotation | §4 | CC6.7 | §164.312(a)(2)(iv) | Art. 32 |
| Audit trail, append-only, tamper-evident | §8 | CC7.2, CC7.3 | §164.312(b) Audit controls, §164.308(a)(1)(ii)(D) | Art. 30, Art. 32 |
| Immutable off-platform audit sink | §8.4 | CC7.2 | §164.312(b) | Art. 30 |
| Retention and secure disposal | §12.2, §5 | CC6.5 | §164.310(d)(2)(i) Disposal | Art. 5(1)(e), Art. 17 |
| DSAR access / portability / erasure | §12.1 | P5.1, P5.2 | §164.524 Access, §164.526 Amendment | Art. 15, 16, 17, 20 |
| Breach detection and response | [20 §4](./20-reliability-dr-and-slos.md) | CC7.3, CC7.4 | §164.308(a)(6) Incident procedures | Art. 33, 34 |
| Backup, PITR, restore drills | [20 §9](./20-reliability-dr-and-slos.md)–[20 §11](./20-reliability-dr-and-slos.md) | A1.2 | §164.308(a)(7) Contingency plan | Art. 32(1)(c) |
| Change management, expand/contract, approvals | [22](./22-release-and-change-management.md) | CC8.1 | §164.308(a)(8) Evaluation | Art. 32(1)(d) |
| Supply-chain integrity (signing, SBOM, scanning) | [22 §7](./22-release-and-change-management.md) | CC8.1, CC9.2 | §164.308(b) Business associate | Art. 28 |
| Egress control / SSRF prevention | §9 | CC6.6 | §164.312(e)(1) | Art. 32 |
| Data residency enforcement | [18 §5](./18-tenant-placement-residency-and-cost.md) | CC6.1 | — | Ch. V (Art. 44–49) |
| Cross-tenant analytics anonymization | [18 §6.2](./18-tenant-placement-residency-and-cost.md) | P6.1 | §164.514 De-identification (adjacent) | Art. 5(1)(b), Recital 26 |
| Sub-processor and vendor control | **Application-specific** | CC9.2 | §164.308(b)(1) | Art. 28 |
| Workforce access review | §6, [18 §6.3](./18-tenant-placement-residency-and-cost.md) | CC6.2, CC6.3 | §164.308(a)(3), (a)(4) | Art. 32(4) |

Gaps deliberately left to the adopting organization: physical security, HR screening, vendor management, the BAA/DPA paper trail, and the risk assessment itself. The platform supplies technical controls and evidence, not a compliance program.

---

## 14. Open items

| Item | Recommended default until decided |
|---|---|
| BYOK / customer-managed keys | §5.2 — platform-managed, BYOK on `dedicated` only |
| Audit chain vs. checkpoints when append throughput becomes the bottleneck | Keep both; move to outbox-batched chain writing above 500 appends/s per tenant (§8.2) |
| Whether blind indexes are permitted on low-entropy regulated values | **No** (§3.3). Revisit only with a documented threat analysis |
| Field-encryption library choice | `cryptography` AESGCM via a `TypeDecorator`; revisit if a vetted envelope library adds key-rotation tooling worth the dependency |
| Audit retention floor per vertical | 7 years; set per tenant where a regulator requires longer |

---

## Neighbor

- Platform rules: [01](./01-platform-architecture.md)
- Authn and RBAC: [09](./09-security-and-rbac.md)
- Offboarding and certificates: [16](./16-tenant-lifecycle-and-control-plane.md)
- Residency and analytics: [18](./18-tenant-placement-residency-and-cost.md)
- Backup, restore, incident response: [20](./20-reliability-dr-and-slos.md)
- Authorization server and token rotation: [015](../Decisions/015-authorization-server-choice.md)
