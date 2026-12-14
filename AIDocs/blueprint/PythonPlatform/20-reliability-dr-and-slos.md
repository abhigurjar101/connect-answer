# 20 — Reliability, disaster recovery, and SLOs

**Status: Decided** (2026-11-17).  
Hosts: [08](./08-hosts-modules-and-runtime.md). Fleet data access: [17](./17-tenant-fleet-data-access.md). Clusters and tiers: [18](./18-tenant-placement-residency-and-cost.md). Retention and audit: [19](./19-data-protection-and-compliance.md). Deploy: [15](./15-deploy-infra-and-local-dev.md).

A database-per-tenant platform fails differently from a single-database one: the common failure is **one tenant broken**, not the platform down. Every rule here follows from that. Nothing is built yet.

---

## 1. Scope and the central rule

> **One tenant's database being unavailable must never make an `api` pod unready, and must never consume the request capacity used by other tenants.**

Everything in §5 (health), §4 (alerting), and §9–§11 (backup/restore) is written to satisfy that sentence.

---

## 2. SLIs and SLOs per host

Measured at the service boundary, excluding client-caused `4xx` other than `429`, over a rolling **30-day** window.

| Host | SLI | SLO | Error budget (30 d) |
|---|---|---|---|
| **Control plane** (tenant resolution read path) | Successful resolutions ÷ attempts | **99.95 %** | 21.6 min |
| `api` — availability | Non-`5xx` responses ÷ eligible requests | **99.9 %** | 43.2 min |
| `api` — read latency | p95 `GET` server time | **≤ 300 ms**, 99 % of 5-min windows | — |
| `api` — write latency | p95 `POST`/`PUT`/`PATCH` server time | **≤ 800 ms** | — |
| `api` — tenant-scoped availability | Non-`5xx` ÷ requests, **per tenant**, worst tenant | **99.5 %** | 3.6 h |
| `bff` — availability | Non-`5xx` ÷ requests | 99.9 % | 43.2 min |
| `bff` — session refresh success | Successful silent refreshes ÷ attempts | 99.95 % | — |
| `continuous_worker` — outbox freshness | Age of the oldest unclaimed due `outbox_message` | p95 **≤ 30 s**, p99 ≤ 2 min | — |
| `continuous_worker` — delivery success | Messages reaching a terminal success ÷ published, within 1 h | 99.9 % | — |
| `scheduler` — misfire rate | Jobs fired within 60 s of `next_fire_at` ÷ due | **≥ 99 %** | — |
| `workflow_worker` — lease pickup | Time from due to lease acquired | p95 ≤ 30 s | — |
| `intelligence` — job success | OCR/classify jobs completing without error ÷ submitted | 99 % | — |
| `intelligence` — latency | p95 per page | ≤ 4 s | — |
| Portals (`main-web`, `admin-web`) | Static asset availability; LCP p75 | 99.95 %; LCP ≤ 2.5 s | — |
| Fleet migration | Tenants at `current` within the planned roll window | **100 %** or an explicit quarantine ([17 §5.3](./17-tenant-fleet-data-access.md)) | — |
| Audit export | Export lag to the immutable sink | p99 ≤ 5 min ([19 §8.4](./19-data-protection-and-compliance.md)) | — |

**Why the control plane is stricter than `api`:** every host depends on it ([16 §7](./16-tenant-lifecycle-and-control-plane.md)). Its budget has to be smaller than the budget of everything it supports.

**Why there is a per-tenant SLI:** a fleet-wide 99.9 % can hide one tenant that has been failing for a week. The worst-tenant number is the one customers experience.

### Error-budget policy

| Budget consumed (30-day window) | Action |
|---|---|
| < 50 % | Normal delivery |
| ≥ 50 % | Reliability work is prioritized alongside features; the next retro names the top consumer |
| ≥ 75 % | Risky changes (schema contract phases, cluster moves, infrastructure upgrades) need an explicit sign-off |
| ≥ 100 % | **Feature deploys freeze** for the affected host. Only reliability fixes, security fixes, and rollbacks ship until the trailing window recovers |
| Exhausted twice in a quarter | Architectural review of that host, recorded as an ADR |

Burn-rate alerting (multi-window, multi-burn-rate against the 99.9 % target):

| Burn rate | Long window | Short window | Severity | Budget consumed if sustained |
|---|---|---|---|---|
| 14.4× | 1 h | 5 min | **Page (P1)** | 2 % in 1 h |
| 6× | 6 h | 30 min | **Page (P2)** | 5 % in 6 h |
| 3× | 1 day | 2 h | Ticket | 10 % in 1 day |
| 1× | 3 days | 6 h | Ticket | 10 % in 3 days |

---

## 3. Telemetry attributes, redaction, and cardinality

### 3.1 Standard attribute set

Present on **every** log record and **every** span, set by the host at the edge and restored by workers from the message/job/workflow envelope ([01 §5](./01-platform-architecture.md)):

| Attribute | Source | Notes |
|---|---|---|
| `tenant_key` | Resolved tenant ([16 §6](./16-tenant-lifecycle-and-control-plane.md)) | **Mandatory.** `-` for pre-resolution and control-plane work |
| `correlation_id` | Inbound header or minted at the edge; propagated through outbox, job, and workflow envelopes | Mandatory. The one id that ties an HTTP request to the webhook it eventually triggered |
| `user_id` | `CurrentUser` | Opaque UUID only. Never username, never email |
| `request_id` | Per hop | Distinguishes retries of one `correlation_id` |
| `trace_id` / `span_id` | OpenTelemetry | |
| `host` / `service.name` | Deployment | `api`, `bff`, `continuous_worker`, … |
| `service.version` / `image_digest` | Build | Ties a symptom to a release ([22 §6](./22-release-and-change-management.md)) |
| `config_version` | Config bundle hash | ([22 §6](./22-release-and-change-management.md)) |
| `module` | Declaring module | `users`, `documents`, … |
| `route` | **Templated** path (`/api/v1/documents/{id}`) | Never the raw path with ids |
| `cluster_id`, `region`, `tenant_tier` | Registry record | Bounded cardinality; safe on metrics too |
| `schema_version` | Registry record | Makes a version-skew bug obvious ([17 §5.4](./17-tenant-fleet-data-access.md)) |
| `job_type` / `message_type` / `workflow_code` | Worker envelopes | |
| `outcome` + `status_code` | Result envelope | |

A log line or span emitted without `tenant_key` and `correlation_id` is a defect; a middleware test asserts both on a representative path of every host.

### 3.2 Redaction backstop

| Rule | Detail |
|---|---|
| Structured only | `structlog` with a processor chain; no `print`, no f-string log messages carrying values |
| Denylist processor | Drops or masks any key matching the never-store list ([19 §2](./19-data-protection-and-compliance.md)): `password`, `token`, `refresh_token`, `access_token`, `otp`, `secret`, `authorization`, `cookie`, `api_key`, `dek`, `private_key`, `prompt`, `completion`, `ocr_text` |
| Classification-driven | Attributes carrying a value classified `confidential` or `regulated` are dropped at the processor ([19 §1](./19-data-protection-and-compliance.md)). Field **names** may be logged; values may not |
| Exception bodies | Exception messages are templated; a database error never carries the bound parameters |
| Headers | Allowlisted before logging; `Authorization`, `Cookie`, `Set-Cookie`, `X-Api-Key` never logged |
| Last line of defence | The collector runs the same denylist. The application being wrong must not be sufficient to leak |
| Testing | A test asserts that a log call with each forbidden key produces a masked record |

### 3.3 The metric cardinality rule

**`tenant_key` is never a metric label** — full rationale and the approved alternatives (trace exemplars, bounded top-N, warehouse aggregates) are in [17 §8.2](./17-tenant-fleet-data-access.md). Latency histograms carry exemplars with `trace_id` so "which tenant was slow" is answered by following one trace.

Allowed metric labels: `host`, `service.version`, `route` (templated), `status_code`, `method`, `module`, `cluster_id`, `region`, `tenant_tier`, `pool_mode`, `job_type`, `message_type`, `outcome`, `reason`. Everything else needs a review.

### 3.4 Sampling

| Signal | Policy |
|---|---|
| Traces | Head sampling 5 % baseline; **tail sampling keeps 100 %** of errors, of requests > 1 s, and of anything with `tenant_tier = dedicated` |
| Logs | `INFO` and above in production; `DEBUG` enabled per tenant for a time-boxed window through a feature flag, with the window enforced by the flag's expiry ([22 §5](./22-release-and-change-management.md)) |
| Metrics | 15 s scrape; no per-request cardinality |

---

## 4. Alert catalog

Every alert names a runbook. An alert without a runbook is deleted or demoted — a page with no documented action is a training exercise at 03:00.

| # | Alert | Condition | Sev | Runbook |
|---|---|---|---|---|
| 1 | `ApiErrorBudgetBurnFast` | 14.4× burn, 1 h / 5 min | P1 | RB-01 Api availability |
| 2 | `ApiErrorBudgetBurnSlow` | 6× burn, 6 h / 30 min | P2 | RB-01 |
| 3 | `ControlPlaneUnavailable` | Control-plane read failures > 1 % for 2 min | **P1** | RB-02 Control plane |
| 4 | `TenantResolutionMissSpike` | `tenant_resolution_miss_total` > 10× baseline for 5 min | P2 | RB-03 Tenant enumeration ([16 §6](./16-tenant-lifecycle-and-control-plane.md)) |
| 5 | `TenantCircuitOpen` | Any per-tenant breaker open > 5 min | P2 | RB-04 Single-tenant DB failure |
| 6 | `TenantCircuitOpenMany` | ≥ 5 tenants on one cluster with breakers open | **P1** | RB-05 Cluster incident |
| 7 | `DbPoolTimeouts` | `db_pool_timeouts_total` rate > 0.1/s for 5 min | P2 | RB-06 Connection budget ([17 §2](./17-tenant-fleet-data-access.md)) |
| 8 | `PgBouncerClientsWaiting` | `cl_waiting` > 0 for 1 min | P2 | RB-06 |
| 9 | `PostgresConnectionsHigh` | `numbackends` > 80 % of `max_connections` | P2 | RB-06 |
| 10 | `ReplicationLagHigh` | Standby lag > 30 s for 5 min | P2 | RB-07 Replication |
| 11 | `XidAgeWarning` / `XidAgeCritical` | `age(datfrozenxid)` > 300 M / > 700 M | P3 / **P1** | RB-08 Wraparound ([17 §7.3](./17-tenant-fleet-data-access.md)) |
| 12 | `AutovacuumStalled` | Oldest dead-tuple-heavy table unvacuumed > 24 h | P3 | RB-09 Vacuum and bloat |
| 13 | `OutboxLagHigh` | Oldest unclaimed due message > 5 min | P2 | RB-10 Dispatcher |
| 14 | `OutboxDeadLetterSpike` | Dead letters > 10× baseline in 15 min | P2 | RB-11 Dead-letter replay |
| 15 | `SchedulerMisfire` | Misfire rate > 1 % over 15 min | P2 | RB-12 Scheduler |
| 16 | `WorkflowLeaseStarvation` | Instances due > 5 min with no lease | P2 | RB-13 Workflow |
| 17 | `FleetMigrationQuarantined` | `fleet_migration_quarantined` > 0 | P2 | RB-14 Fleet migration ([17 §5.3](./17-tenant-fleet-data-access.md)) |
| 18 | `FleetMigrationStalled` | A run with no progress for 30 min | P2 | RB-14 |
| 19 | `SchemaVersionUnsupported` | Any tenant below `min_supported_schema_version` | **P1** | RB-15 Version skew ([17 §5.4](./17-tenant-fleet-data-access.md)) |
| 20 | `DefinitionSyncFailure` | Any failure | P2 | RB-16 Definition sync |
| 21 | `BackupFailed` | Any scheduled backup not completed on time | **P1** | RB-17 Backup |
| 22 | `WalArchiveLag` | Archive lag > 5 min | **P1** | RB-17 |
| 23 | `RestoreDrillOverdue` | Last successful drill > 35 days | P2 | RB-18 Restore drill |
| 24 | `AuditChainVerificationFailed` | Any chain or checkpoint failure | **P1 security** | RB-19 Audit integrity ([19 §8.6](./19-data-protection-and-compliance.md)) |
| 25 | `AuditExportLag` | Lag to the immutable sink > 15 min | P2 | RB-20 Audit export |
| 26 | `KeyRotationOverdue` | Any key type past 110 % of cadence | P2 | RB-21 Key rotation ([19 §4](./19-data-protection-and-compliance.md)) |
| 27 | `JwksKeyAge` | Active signing key > 100 days | P2 | RB-22 JWKS rotation |
| 28 | `UnknownKidSpike` | `jwt_unknown_kid_total` > 100/min | P2 | RB-22 |
| 29 | `AuthFailureSpike` | Failed logins > 20× baseline for 5 min | P2 | RB-23 Credential attack |
| 30 | `EgressGuardBlockSpike` | SSRF guard denials > 50/min | P2 | RB-24 Egress ([19 §9](./19-data-protection-and-compliance.md)) |
| 31 | `WebhookEndpointsDisabled` | > 5 endpoints auto-disabled in 1 h | P3 | RB-25 Webhooks |
| 32 | `ResidencyMismatch` | Reconciler finds a tenant off-region | **P1 compliance** | RB-26 Residency ([18 §5.4](./18-tenant-placement-residency-and-cost.md)) |
| 33 | `StorageQuotaHigh` | Cluster storage > 80 % | P2 | RB-27 Capacity |
| 34 | `NoOpenClusterHeadroom` | No `open` cluster below 50 % fill in a region | P3 | RB-27 |
| 35 | `WorkerDrainTimeout` | Pod terminated with work still leased | P3 | RB-28 Deploy drain ([22 §3](./22-release-and-change-management.md)) |
| 36 | `IntelligenceQueueDepth` | Queue depth > 2× capacity for 10 min | P3 | RB-29 Intelligence |
| 37 | `PortalVersionMismatch` | `/version.json` disagrees with the expected digest | P3 | RB-30 Portal rollback |

### Severity definitions

| Sev | Meaning | Response | Comms |
|---|---|---|---|
| **P1** | Many tenants affected, data at risk, or a security/compliance breach | Page immediately, 15-min ack | Status page + incident channel |
| **P2** | One tenant or one subsystem degraded; budget burning | Page in business hours, 1-h ack | Incident channel |
| **P3** | Degraded but contained; no customer impact yet | Ticket, next working day | Ticket |

Every P1 produces a written postmortem within 5 working days, with at least one action item carrying an owner and a date. A P1 caused by a missing control gets a new row in this catalog.

---

## 5. Health and probe semantics

### 5.1 The three probes

| Probe | Endpoint | Checks | Fails when | K8s settings |
|---|---|---|---|---|
| **Liveness** | `/health/live` | Process is up, event loop responsive (a scheduled callback ran within 2 s), no deadlock | Only when a restart is the right fix | `periodSeconds: 10`, `failureThreshold: 3`, `timeoutSeconds: 2` |
| **Readiness** | `/health/ready` | **Control plane** reachable, **Platform DB** reachable, **broker** reachable (workers/publishers), **cache** reachable (degraded-tolerant) | A dependency that affects **all** tenants is down | `periodSeconds: 10`, `failureThreshold: 3`, `successThreshold: 1` |
| **Startup** | `/health/startup` | Config loaded, migrations of the **Platform** DB verified at head, control-plane handshake, pinned-tenant warm-up ([17 §1](./17-tenant-fleet-data-access.md)) | Budget exhausted | `periodSeconds: 5`, `failureThreshold: 24` (**120 s budget**) |

**Decided: `/health/ready` never touches a tenant database.** Not one, not a sample, not "the first ten". With 1 000 tenant databases, any tenant-touching readiness check means the probability of a healthy pod being marked unready approaches certainty, and a readiness check that opens tenant databases is also a fleet-wide connection storm every 10 seconds ([17 §2](./17-tenant-fleet-data-access.md)).

| Also forbidden in readiness | Why |
|---|---|
| Definition sync | Writes on every pod start ([17 §6](./17-tenant-fleet-data-access.md)) |
| Fleet migration check | Minutes of work on a 10-second probe |
| Any external provider (SMTP, Twilio, intelligence) | Their outage is not our unreadiness; handle it with a circuit breaker at the call site |
| Cache *hard* dependency | Cache down is degraded, not unready — except where an authorization decision needs it, which fails closed per request ([01 §8](./01-platform-architecture.md)) |

Startup probe details: the budget is 120 s; exceeding it restarts the pod. Pinned-tenant warm-up runs **concurrently with** readiness, not as a gate — a pinned tenant whose database is down must not stop the pod from serving every other tenant.

### 5.2 What a single failing tenant database produces

```text
request → tenant resolved → engine acquire → connect fails
   → per-tenant circuit breaker records a failure
   → ApiResponse 503  { "code": "tenant_database_unavailable",
                        "retry_after": 30 }
   → metric db_connect_failures_total{cluster_id}   (no tenant label)
   → log + span carry tenant_key                    (3.1)
   → pod readiness: UNCHANGED
```

| Rule | Value |
|---|---|
| Status | **503** `tenant_database_unavailable` with `Retry-After: 30`. Not 500 — it is a dependency outage, and the distinction drives both the SLI and the client's retry behaviour |
| Breaker scope | Per **tenant**, and a second breaker per **cluster** |
| Open after | 5 consecutive connect/query failures, **or** 50 % failures over a 20-request window with a minimum of 10 requests, within 30 s |
| Open behaviour | Fail fast: 503 without attempting a connection. This is the capacity protection — without it, 10 000 requests for one dead tenant occupy every worker waiting on a 3-second connect timeout |
| Half-open | After **15 s**, allow 1 probe request |
| Close | 3 consecutive successes |
| Cluster breaker | Opens when ≥ 5 tenant breakers on one cluster are open → alert 6, and the dispatcher stops claiming work for that cluster so the broker does not fill with doomed retries |
| Worker behaviour | A worker **nacks with requeue** and applies back-off for the affected tenant; it does not dead-letter work because of a transient infrastructure outage |
| UI behaviour | Portals show a tenant-scoped "temporarily unavailable, retrying" state, not a generic error page ([13](./13-ui-contracts-auth-and-data.md)) |
| Never | Marking the pod unready, restarting the pod, or evicting other tenants' engines |

### 5.3 Graceful shutdown

Drain semantics on `SIGTERM` for every host are specified once, in [22 §3](./22-release-and-change-management.md).

---

## 6. Retention of telemetry and backups

Full retention schedule for every data class: [19 §12.2](./19-data-protection-and-compliance.md). The numbers that matter operationally:

| Item | Retention |
|---|---|
| Application logs | 30 days hot, 1 year cold |
| Traces | 7 days sampled, 30 days for errors |
| Metrics | 15 months downsampled |
| **Backups / PITR window** | **35 days** — the number quoted on deletion certificates ([16 §5](./16-tenant-lifecycle-and-control-plane.md)) |
| Weekly per-tenant logical dumps | 90 days |
| Monthly archival backup | 12 months (where a contract requires it) |
| Audit entries | 7 years, in the tenant DB and the immutable sink ([19 §8](./19-data-protection-and-compliance.md)) |

PII in telemetry is governed by [19 §1](./19-data-protection-and-compliance.md) and the redaction backstop in §3.2: field names yes, confidential values no, regulated values never.

---

## 7. Backup strategy

Three different things are being protected, and they need three different mechanisms.

| What | Mechanism | Frequency | Why |
|---|---|---|---|
| **Control plane** | Continuous WAL archiving + daily full base backup + cross-AZ sync standby | Continuous | Losing it means no tenant can be routed. It is small, so continuous protection is cheap |
| **Platform DB** | Continuous WAL archiving + daily full | Continuous | Scheduler and work-item state; losing it duplicates or drops jobs |
| **Tenant clusters** (all databases on an instance) | **Physical** base backup + continuous WAL archive **per cluster** (pgBackRest or the managed equivalent) | Full weekly, differential daily, WAL continuous | One chain covers all 200 tenant databases on the cluster. Per-tenant physical backups are not a thing — tenants share a WAL stream |
| **Per-tenant granularity** | **Logical** `pg_dump -Fd` per tenant database | Weekly for `standard`, daily for `large`/`dedicated` | This is what makes "restore one tenant to last Tuesday" fast without touching the cluster. The physical chain is for cluster disasters and precise PITR |
| **Object storage** | Bucket versioning + cross-AZ replication + lifecycle rules | Continuous | Documents are not in the database |
| **Immutable audit sink** | Object Lock, compliance mode | Continuous | Not a backup — evidence ([19 §8.4](./19-data-protection-and-compliance.md)) |
| **Secrets / KMS** | Provider-managed replication; wrapped-DEK export to a sealed offline copy | Per rotation | A lost DEK is unrecoverable data loss ([19 §5](./19-data-protection-and-compliance.md)) |
| **Configuration and IaC** | Git | Per commit | Config is code ([22 §6](./22-release-and-change-management.md)) |

| Rule | Detail |
|---|---|
| Verification | Every base backup is verified on completion (`pgbackrest verify` / checksum validation). An unverified backup is a failed backup → alert 21 |
| Monitoring | Backup age, WAL archive lag, chain integrity, and restore-drill recency are first-class metrics, not a cron job's exit code in a log |
| Isolation | Backup storage is in a **separate account/subscription** with its own credentials; the production application role cannot delete backups. Ransomware and a bad script are the same threat model |
| Encryption | SSE-KMS with the regional key **plus** the backup tool's own encryption ([19 §3.1](./19-data-protection-and-compliance.md)) |
| Residency | Backups never leave the tenant's region ([18 §5.2](./18-tenant-placement-residency-and-cost.md)). DR copies go to a second **zone or region inside the same residency zone** |

---

## 8. PITR configuration

```ini
# postgresql.conf — tenant cluster
wal_level = replica
archive_mode = on
archive_timeout = 60s              # bounds RPO for a low-write cluster
archive_command = 'pgbackrest --stanza=eu-prod-03 archive-push %p'
max_wal_senders = 10
wal_keep_size = 4GB                # bridge brief archive hiccups
checkpoint_timeout = 15min
max_slot_wal_keep_size = 64GB      # a stuck slot must not fill the volume
full_page_writes = on
wal_compression = on
track_commit_timestamp = on        # makes "what time was this row written" answerable
restore_command = 'pgbackrest --stanza=eu-prod-03 archive-get %f "%p"'
recovery_target_action = 'promote'
```

| Setting | Value | Rationale |
|---|---|---|
| PITR window | **35 days** | Matches the retention statement on deletion certificates ([19 §12.3](./19-data-protection-and-compliance.md)) |
| Granularity | Any transaction boundary within the window, targeted by time, LSN, or named restore point | `pg_create_restore_point('pre-migration-<rev>')` is written by the fleet runner **before** each tenant's migration, which turns [17 §5.5](./17-tenant-fleet-data-access.md) recovery into a named target rather than a guessed timestamp |
| `max_slot_wal_keep_size` | 64 GB | An abandoned logical-replication slot from an analytics pipeline ([18 §6](./18-tenant-placement-residency-and-cost.md)) must not fill the data volume and take down 200 tenants |
| Archive lag alert | > 5 min | Archive lag is unprotected data, directly against RPO (alert 22) |

---

## 9. RPO / RTO by tier

| Scope | RPO | RTO | Mechanism | Backup retention |
|---|---|---|---|---|
| **Control plane** | **≤ 1 min** | **≤ 30 min** | Sync standby + continuous WAL ([16 §7](./16-tenant-lifecycle-and-control-plane.md)) | 35 days |
| **Platform DB** | ≤ 1 min | ≤ 30 min | Sync standby + continuous WAL | 35 days |
| Tenant — `dedicated` | **≤ 1 min** | **≤ 1 h** | Own cluster, sync standby, daily logical dump | 35 days + 12-month archival |
| Tenant — `large` | ≤ 5 min | ≤ 4 h | Cluster PITR + daily logical dump | 35 days |
| Tenant — `standard` | ≤ 5 min | ≤ 4 h | Cluster PITR + weekly logical dump | 35 days |
| Tenant — `trial` | ≤ 24 h | ≤ 48 h | Daily logical dump only | 7 days |
| Object storage | ~0 (versioned) | ≤ 1 h | Versioning + replication | Per [19 §12.2](./19-data-protection-and-compliance.md) |
| Immutable audit sink | 0 | n/a | WORM; never restored, only read | 7 years |
| Whole-region loss | Per §12 | Per §12 | DR strategy | — |

RPO is measured against the **archive**, not the primary: data that exists only on a primary that has been lost is lost. That is why `archive_timeout = 60s` and the archive-lag alert exist.

---

## 10. Worked procedure: single-tenant point-in-time restore

Scenario: tenant `acme` on cluster `eu-prod-03` had its `document_item` rows mass-deleted by a bad script at **14:07 UTC**. Target: restore to **14:05 UTC**, affecting **only** `acme`. 199 other tenants are on the same cluster and must not be touched.

**The core constraint:** PITR is a *cluster* operation. You cannot rewind one database inside a running instance. So the shape is always: restore the cluster elsewhere, extract the one database, bring it back.

| # | Step | Command shape | Notes |
|---|---|---|---|
| 1 | **Declare an incident, stop the bleeding.** Suspend the tenant ([16 §4](./16-tenant-lifecycle-and-control-plane.md)) so no further writes land. Record the decision and the target time | `POST /control/tenants/acme/suspend` | Suspension is reversible; a half-restored database is not |
| 2 | Note the current state for reconciliation: max `audit_entry.chain_seq`, max `outbox_message.seq`, and the registry `concurrency_token` | SQL | This is how writes between 14:05 and now are identified later |
| 3 | **Provision a scratch instance** of the same Postgres major, same region, sized to hold the whole cluster | IaC / managed restore-to-new-instance | Capacity and cost: a full-cluster restore. Budget for it in advance |
| 4 | **Restore the cluster chain to the scratch instance with the time target** | `pgbackrest --stanza=eu-prod-03 --type=time --target='2026-11-17 14:05:00+00' --delta restore` | Or `--type=name --target='pre-migration-a1b2c3d4'` for a migration rollback |
| 5 | Start the scratch instance in recovery; wait for `recovery_target` reached and promotion | `pg_ctl start`; watch `pg_is_in_recovery()` | 15–60 min for a 1 TB cluster |
| 6 | **Verify the point** in the scratch copy: `SELECT count(*) FROM document_item` in `t_acme` shows the pre-deletion count; spot-check a few known rows | `psql -d t_acme` | If the count is still wrong, adjust the target and re-run from 4. This is why a scratch instance is used instead of touching production |
| 7 | **Dump only the one database** | `pg_dump -Fd -j 4 -d t_acme -f /restore/t_acme` | Parallel directory format. A 50 GB tenant dumps in ~10–20 min |
| 8 | On the **live** cluster, create a staging database and restore into it | `createdb t_acme_restored` ; `pg_restore -j 4 -d t_acme_restored /restore/t_acme` | Confirm the live cluster has headroom ([18 §2](./18-tenant-placement-residency-and-cost.md)) before starting |
| 9 | **Apply role GUCs and grants** to the staging database ([17 §3.2](./17-tenant-fleet-data-access.md), [19 §8.1](./19-data-protection-and-compliance.md)) | `ALTER ROLE … IN DATABASE …`, audit grants | A restored database without the audit grants is an integrity gap |
| 10 | **Verify** the staging database using the same checks as a cluster move ([18 §4.2](./18-tenant-placement-residency-and-cost.md)): schema version, table inventory, row counts against the scratch copy, sequence values, no `INVALID` indexes, audit chain verification ([19 §8.6](./19-data-protection-and-compliance.md)) | verification job | Sequences are the classic miss: `pg_restore` sets them, but identity columns on partitions need checking |
| 11 | **Replay pending privacy erasures** against the restored data | privacy job, scoped to this tenant | **Mandatory** ([19 §12.3](./19-data-protection-and-compliance.md)). A restore that reintroduces erased personal data is a compliance incident |
| 12 | **Reconcile the gap.** Writes between 14:05 and the suspension at ~14:20 exist only in the old database. Decide per table: replay from the audit trail and unsent outbox rows, re-import from the old database for untouched tables, or accept the loss within the tier's RPO. Record the decision | manual + scripted | This is the step that takes judgement; everything else is mechanical |
| 13 | **Cut over:** rename the old database aside, rename the staging database into place (or, preferred, update `database_name` + `database_reference` on the registry), bump `concurrency_token`, publish `tenant.invalidated:acme` so every engine cache drops the old DSN ([17 §1](./17-tenant-fleet-data-access.md)) | control-plane API | A registry flip is reversible; a rename is not |
| 14 | **Resume** the tenant, run the synthetic smoke (login + read + write), watch its error rate for 30 min | `POST /control/tenants/acme/resume` | |
| 15 | Keep the old database **read-only for 7 days**, then drop. Destroy the scratch instance. Write the postmortem | | The old database is the only copy of the 14:05–14:20 writes |

| Budget | Value |
|---|---|
| Realistic RTO, 50 GB tenant on a 1 TB cluster | **2–4 hours**, dominated by steps 4–5 |
| Realistic RTO, `trial` tenant from a logical dump | **15–30 minutes** (steps 3–6 collapse to a `pg_restore` of one dump) |
| Faster path for `large`/`dedicated` | Their **daily logical dump** restores directly into a staging database — use it whenever the target time is acceptable at dump granularity, and reserve full PITR for sub-day precision |
| Pre-requisite | The scratch-instance capacity and the IAM to create it must exist **before** the incident. Discovering a quota limit at step 3 is how a 4-hour RTO becomes a 12-hour one |

---

## 11. Restore drills as a release gate

An untested backup is a hypothesis.

| Drill | Cadence | Scope | Pass criteria |
|---|---|---|---|
| **Single-tenant logical restore** | **Monthly**, rotating cluster | Restore a randomly chosen tenant's weekly dump into a staging database and verify | Completes within the tier RTO; all §10 step-10 checks pass |
| **Single-tenant PITR** | **Quarterly** | The full §10 procedure against a non-production copy, timed | Completes within RTO; the written runbook needed no undocumented step |
| **Full-cluster restore** | **Quarterly**, rotating cluster | Restore an entire cluster to a scratch instance | All databases present, all at the expected `schema_version` |
| **Control-plane restore** | **Quarterly** | Restore the control plane and resolve tenants against it | Resolution works; RTO ≤ 30 min |
| **Region failover** | **Semi-annual** | §12, in a game-day format | Documented RTO met or the gap is ticketed |
| **Key-recovery drill** | Semi-annual | Unwrap a tenant DEK from the sealed copy and decrypt a known ciphertext | Succeeds ([19 §4](./19-data-protection-and-compliance.md)) |

| Rule | Detail |
|---|---|
| Record | Every drill writes a `restore_drill` record: date, scope, operator, wall-clock per phase, pass/fail, findings, runbook edits made |
| **Release gate** | `tools/verify-release` **fails** when the most recent successful single-tenant drill is older than **35 days** (the PITR window) or the most recent full-cluster drill is older than **120 days**. Overriding the gate requires a named approver and a ticket ([22 §8](./22-release-and-change-management.md)) |
| Pre-GA | A full set of drills — all six — must pass before the first production tenant is onboarded ([06 §6](./06-improvements-and-launch-readiness.md)) |
| Automation | Drills are scripted. A drill that only one person can run has not reduced the risk it was meant to reduce |
| Timing truth | Record wall-clock per phase, not just pass/fail. The RTO table in §9 is a claim; drill timings are the evidence |

---

## 12. DR region strategy

> **v1 scope ([017](../Decisions/017-single-infrastructure-v1-scope.md)):** one region. Control plane, Platform DB, and the tenant cluster each run a **primary + in-region standby**; PITR backups are copied to a second region inside the same residency zone, and recovery there is **backup-based** (rebuild from IaC + restore, RTO 4–12 h). The warm-standby region below is the growth posture, adopted when a contract requires RTO < 4 h.

**Decided baseline (growth posture): warm standby for the control plane and Platform DB; backup-based recovery for tenant clusters; streaming replication only for the `dedicated` tier.**

| Component | DR posture | RTO | RPO |
|---|---|---|---|
| Control plane | **Warm standby**: cross-region async replica, kept running, promotable | ≤ 30 min | ≤ 1 min |
| Platform DB | Warm standby | ≤ 60 min | ≤ 1 min |
| Tenant clusters (`standard`, `large`) | **Backup-based**: cross-region (within the residency zone) backup replication; clusters rebuilt from IaC and restored on demand | **4–12 h**, cluster by cluster, prioritized by tier | ≤ 5 min (archive lag) |
| Tenant clusters (`dedicated`) | Cross-region streaming replica | ≤ 1 h | ≤ 1 min |
| Object storage | Cross-region replication inside the residency zone | ≤ 1 h | minutes |
| App hosts | Stateless; IaC-deployed into the DR region, images pulled from a replicated registry | ≤ 30 min | n/a |
| Broker | Rebuilt empty; the **outbox is the source of truth**, so undelivered messages re-dispatch from the tenant databases ([01 §9](./01-platform-architecture.md)) | ≤ 30 min | n/a |
| DNS / ingress | Health-checked failover; TTL **60 s** | ≤ 5 min | n/a |

| Rule | Detail |
|---|---|
| **Residency is absolute** | DR for an EU tenant is another EU region. There is no "fail over to US in an emergency" — [18 §5.2](./18-tenant-placement-residency-and-cost.md) has no emergency exception |
| Restore priority | `dedicated` → `large` → `standard` → `trial`, and within a tier by cluster, so the first customers are serving while later clusters restore |
| Partial operation | A region failover may bring up the control plane with a subset of clusters. Tenants whose cluster is not yet restored get the §2 `provisioning`-style **503** (`tenant_unavailable`), not a 500 and not a silent empty result |
| Declaration | Failover is a human decision with a named role, not an automatic trigger. Automatic cross-region failover on a flapping health check is its own outage |
| Cost honesty | Warm standby for everything would roughly double the §8 cost envelope in [18](./18-tenant-placement-residency-and-cost.md). The tiered posture is the deliberate trade; it is stated in customer-facing SLAs |
| Reversal trigger | A contractual RTO under 1 hour for `standard` tenants would force streaming replication fleet-wide and a cost re-plan |

**Open:** active-active across regions. **Recommended default: no.** Database-per-tenant with a single writer per tenant is incompatible with multi-region writes without conflict resolution the platform does not have. Revisit only if a tenant needs sub-minute RTO with zero data loss, and then as a per-tenant `dedicated` arrangement.

---

## 13. Runbook index

Runbooks live under `AIDocs/Runbooks/` (or the adopting repo's equivalent) and are **Must exist** before launch ([10 §8](./10-base-capability-matrix.md)). Each has the same shape: symptom → verify → immediate mitigation → root-cause steps → recovery → comms → follow-up.

| Id | Runbook | Primary alert |
|---|---|---|
| RB-01 | Api availability / latency degradation | 1, 2 |
| RB-02 | Control-plane outage and degraded mode | 3 |
| RB-03 | Tenant enumeration / resolution-miss spike | 4 |
| RB-04 | Single-tenant database failure | 5 |
| RB-05 | Cluster-wide database incident | 6 |
| RB-06 | Connection budget exhaustion (pool, PgBouncer, Postgres) | 7, 8, 9 |
| RB-07 | Replication lag and failover | 10 |
| RB-08 | Transaction-ID wraparound | 11 |
| RB-09 | Autovacuum stall and bloat remediation | 12 |
| RB-10 | Outbox dispatcher lag | 13 |
| RB-11 | Dead-letter triage and replay | 14 |
| RB-12 | Scheduler misfires | 15 |
| RB-13 | Workflow lease starvation | 16 |
| RB-14 | Fleet migration failure and quarantine clearing | 17, 18 |
| RB-15 | Schema version skew | 19 |
| RB-16 | Definition sync failure | 20 |
| RB-17 | Backup failure and WAL archive lag | 21, 22 |
| RB-18 | Restore drill execution (the §10 procedure) | 23 |
| RB-19 | Audit integrity failure | 24 |
| RB-20 | Audit export backlog | 25 |
| RB-21 | Key rotation (root, DEK, DB credential) | 26 |
| RB-22 | JWKS signing-key rotation and emergency rotation | 27, 28 |
| RB-23 | Credential-stuffing / auth failure spike | 29 |
| RB-24 | Egress guard denials and SSRF investigation | 30 |
| RB-25 | Webhook endpoint failures and re-enablement | 31 |
| RB-26 | Residency mismatch remediation | 32 |
| RB-27 | Cluster capacity and tenant rebalancing | 33, 34 |
| RB-28 | Deploy drain and stuck leases | 35 |
| RB-29 | Intelligence worker saturation | 36 |
| RB-30 | Portal rollback | 37 |
| RB-31 | Tenant provision / suspend / retire / purge | — ([16 §4](./16-tenant-lifecycle-and-control-plane.md)) |
| RB-32 | Tenant cluster move | — ([18 §4.1](./18-tenant-placement-residency-and-cost.md)) |
| RB-33 | Region failover | — (§12) |
| RB-34 | Security incident and breach notification | — ([19 §13](./19-data-protection-and-compliance.md)) |

---

## 14. Open items

| Item | Recommended default until decided |
|---|---|
| Per-tenant SLA commitments in contracts | Publish the §9 tier table internally; commit externally only for `dedicated` |
| Active-active multi-region | No (§12) |
| Synthetic monitoring coverage | One synthetic login + read + write per region per 5 min, plus one per `dedicated` tenant |
| Chaos testing | Start with scheduled single-tenant database kill tests in staging to prove §5.2; expand later |
| Whether `trial` tenants get PITR at all | No — daily logical dump only, stated in the trial terms |

---

## Neighbor

- Hosts and runtime paths: [08](./08-hosts-modules-and-runtime.md)
- Fleet engines, pools, metrics: [17](./17-tenant-fleet-data-access.md)
- Clusters, tiers, residency: [18](./18-tenant-placement-residency-and-cost.md)
- Keys, audit integrity, retention: [19](./19-data-protection-and-compliance.md)
- Deploy, drain, release gates: [22](./22-release-and-change-management.md)
