# 18 — Tenant placement, residency, and cost

**Status: Decided** (2026-11-17).  
Lifecycle and registry: [16](./16-tenant-lifecycle-and-control-plane.md). Connection and migration mechanics: [17](./17-tenant-fleet-data-access.md). Protection rules: [19](./19-data-protection-and-compliance.md). Envelope ADR: [016](../Decisions/016-tenant-placement-and-fleet-scale.md).

> **v1 scope ([017](../Decisions/017-single-infrastructure-v1-scope.md)):** one region, one cluster. Built now: the `tenant_cluster` table (§2) with **one row**, `tenant_registry.cluster_id`, and the residency zone recorded on each tenant. Everything else in this document — placement scoring (§3), tiers and cluster moves (§4), the residency reconciler and multi-region rules (§5), the cross-tenant analytics pipeline (§6), and cost attribution (§8.3) — is the growth design, built when its 017 trigger fires.

Database-per-tenant only works if *where* a tenant lives is a modelled, queryable decision rather than whichever instance had room on the day. Nothing is built yet.

---

## 1. Concepts

| Term | Meaning |
|---|---|
| **Cluster** | One operational unit: a Postgres primary + standby + read replica, its PgBouncer pair, its backup chain, and the set of tenant databases on it |
| **Region** | A geography with its own control plane, clusters, object storage, and warehouse. The residency boundary |
| **Tier** | The service class of a tenant: `trial`, `standard`, `large`, `dedicated` |
| **Placement** | The assignment of a tenant to a cluster, recorded as `tenant_registry.cluster_id` |
| **Residency zone** | The legal constraint on where a tenant's data may exist: `eu`, `us`, … |

A cluster belongs to exactly one region. A tenant belongs to exactly one cluster. There is no tenant whose data spans clusters.

---

## 2. `tenant_cluster`

Lives in the **control plane**, beside `tenant_registry` ([16 §3](./16-tenant-lifecycle-and-control-plane.md)).

| Column | Type | Notes |
|---|---|---|
| `id` | `UUID` PK | UUIDv7 |
| `code` | `VARCHAR(40)` unique | e.g. `eu-prod-03` |
| `region` | `VARCHAR(20)` | `eu`, `us`, … |
| `residency_zone` | `VARCHAR(20)` | Usually equals `region`; separated so a region can host more than one legal zone |
| `tier` | `VARCHAR(20)` | `shared` \| `dedicated` \| `support` \| `trial` |
| `status` | `VARCHAR(20)` | `open` \| `draining` \| `closed` \| `maintenance` |
| `capacity_tenants` | `INT` | Soft cap; default **200** ([016](../Decisions/016-tenant-placement-and-fleet-scale.md)) |
| `capacity_tenants_hard` | `INT` | Refuse placement above it; default **300** |
| `current_tenants` | `INT` | Maintained by the provisioner; reconciled nightly against `tenant_registry` |
| `capacity_connections` | `INT` | Postgres `max_connections` minus reserves — the §2 budget in [17](./17-tenant-fleet-data-access.md) |
| `capacity_storage_gb` | `INT` | Provisioned volume |
| `used_storage_gb` | `INT` | Sampled hourly |
| `postgres_endpoint_ref` | `VARCHAR(200)` | Secret-store path for the writer endpoint |
| `pgbouncer_txn_endpoint_ref` / `pgbouncer_session_endpoint_ref` | `VARCHAR(200)` | The two listeners from [17 §2.5](./17-tenant-fleet-data-access.md) |
| `replica_endpoint_ref` | `VARCHAR(200)` NULL | Read replica, when enabled |
| `postgres_major` | `SMALLINT` | 16, 17, … — placement must not mix majors for one migration cohort |
| `backup_chain_ref` | `VARCHAR(200)` | pgBackRest/managed stanza ([20 §9](./20-reliability-dr-and-slos.md)) |
| `maintenance_window` | `VARCHAR(40)` | Cluster-local, e.g. `Sun 02:00-05:00 UTC+1` |
| `created_at` / `updated_at` / `concurrency_token` | | |

FK: `tenant_registry.cluster_id → tenant_cluster(id)`, `ON DELETE RESTRICT`. A cluster with tenants cannot be deleted; it is `closed` and emptied first.

Derived check, enforced by the provisioner and a nightly reconciler: `tenant_registry.data_region = tenant_cluster.residency_zone` for every tenant. A mismatch is a **P1** compliance incident, not a data-quality warning.

---

## 3. Placement policy on provision

Input: requested `residency_zone`, `tier`, `plan_code`, optional operator override.

```text
candidates = clusters WHERE residency_zone = requested
                        AND status = 'open'
                        AND postgres_major = target_major
                        AND tier_compatible(cluster.tier, tenant.tier)

reject if candidates is empty      → 409 no_capacity_in_region   (never silently cross a region)
filter   current_tenants < capacity_tenants_hard
filter   projected_connections < 0.8 × capacity_connections      (17 §2.1 formula)
filter   used_storage_gb + expected_tenant_gb < 0.8 × capacity_storage_gb

score = 0.5 × (1 - tenant_fill) + 0.3 × (1 - storage_fill) + 0.2 × (1 - connection_fill)
choose argmax(score);  ties broken by lowest current_tenants
```

| Rule | Decided |
|---|---|
| Region | **Never** inferred. The provision request must state the residency zone, and placement never crosses it (§5) |
| `dedicated` tier | Placed on a cluster with `tier = 'dedicated'` and `capacity_tenants = 1`. Creating that cluster is part of the provision operation and may take minutes — hence the async 202 in [16 §4](./16-tenant-lifecycle-and-control-plane.md) |
| `trial` tier | Placed on pre-warmed `tier = 'trial'` clusters with a higher `capacity_tenants` (**400**) and lower per-tenant expectations, so a trial surge never lands on paying tenants |
| Operator override | Allowed; must supply a reason; recorded in `tenant_lifecycle_event` |
| Record the reason | `tenant_registry` carries `placement_reason` (`auto-balanced`, `operator:<ticket>`, `dedicated-tier`, `moved-from:<cluster>`) |
| No capacity | **409** `no_capacity_in_region` and an operational alert. Creating a cluster is an infrastructure change, not something a provision request performs implicitly |
| Headroom policy | Each region keeps at least one `open` cluster below **50 %** tenant fill at all times; a job alerts when that stops being true |
| Postgres major | A cluster's major version is fixed. Major upgrades are a tenant **move** (§4) or an in-place cluster upgrade in a maintenance window — never a per-tenant decision |

---

## 4. Density and tiering

| Tier | Tenants/cluster | Expected size | Engine pinning ([17 §1](./17-tenant-fleet-data-access.md)) | Pool | Backup | Typical customer |
|---|---|---|---|---|---|---|
| `trial` | up to 400 | < 1 GB | No | 1+1 | Daily logical only; RPO 24 h | Self-service trial ([16 §9](./16-tenant-lifecycle-and-control-plane.md)) |
| `standard` | up to 200 | 1–50 GB | No | 1+3 | Cluster PITR; RPO 5 min | Most tenants |
| `large` | up to 50 | 50–500 GB | Yes | 1+5 | Cluster PITR + weekly per-tenant dump | High-volume ERP tenant |
| `dedicated` | **1** | any | Yes (always warm) | 2+6 | Own chain, own PITR target | Regulated or contractual isolation |

**Decided triggers for promoting a tenant's tier** (evaluated nightly, raised as an operator task, never auto-applied):

| Trigger | Promote to |
|---|---|
| Database size > 50 GB, or > 25 % of its cluster's storage | `large` |
| Sustained connection use > 15 % of the cluster budget | `large` |
| p95 query time on this tenant > 3× the cluster median for 7 days | `large` |
| Contractual isolation, BYOK ([19 §5](./19-data-protection-and-compliance.md)), or a regulator requirement | `dedicated` |
| Database size > 500 GB | `dedicated` |

Noisy-neighbour defences that apply *before* promotion: per-tenant rate and concurrency limits ([01 §10](./01-platform-architecture.md)), `max_db_connections` per tenant in PgBouncer ([17 §4.3](./17-tenant-fleet-data-access.md)), `statement_timeout` ([17 §3.2](./17-tenant-fleet-data-access.md)), and per-tenant job concurrency caps. Promotion is the last resort, not the first.

### 4.1 Moving a tenant between clusters

The same procedure covers rebalancing, tier promotion, major-version moves, and region evacuation within a zone. `move_state` on the registry row ([16 §3](./16-tenant-lifecycle-and-control-plane.md)) is the state machine.

| Step | Action | `move_state` | Tenant impact |
|---|---|---|---|
| 0 | Pre-flight: target cluster `open`, capacity fits, same `residency_zone`, same or newer `postgres_major`, tenant `migration_state = current`, no fleet migration in flight | `none` | none |
| 1 | Create target database + role + GUCs; begin copy. **Decided default: logical replication** (publication on source, subscription on target) for `standard`/`large`; `pg_dump -Fd -j` + `pg_restore -j` for `trial` and for anything under 5 GB | `copying` | none |
| 2 | Wait for replication lag < 5 s and verify row counts converge | `copying` | none |
| 3 | **Read-only cutover window opens.** Writes return **503** `tenant_read_only_migration` with `Retry-After`; reads continue from the source. Workers stop claiming for this tenant; the dispatcher skips it; scheduled jobs for it are deferred | `read_only` | writes refused |
| 4 | Drain in-flight transactions (≤ 15 s), final sync, stop replication, reset target sequences and identity columns | `read_only` | writes refused |
| 5 | **Verify** (§4.2). Any failure → abort, revert to the source, `move_state = none`, no customer-visible change beyond the window | `verifying` | writes refused |
| 6 | Flip `cluster_id` + `database_reference` + `database_name` on the registry, bump `concurrency_token`, publish `tenant.invalidated:{key}` so every engine cache drops the old DSN ([17 §1](./17-tenant-fleet-data-access.md)) | `none` | window closes |
| 7 | Source database set to `CONNECT = false` and retained **72 h**, then dropped. `current_tenants` adjusted on both clusters | `none` | none |

| Budget | Value |
|---|---|
| Target read-only window | **< 120 s** for `standard`; **< 300 s** for `large` |
| Hard abort | Window exceeds 2× target → abort and revert |
| Scheduling | Tenant's own off-peak hours, notified in advance for `large`/`dedicated` |
| Concurrency | **1** move per cluster at a time; **4** fleet-wide |
| Rollback point | Everything before step 6 is a no-op abort. After step 6, rollback means moving back |

### 4.2 Verification before the flip (all must pass)

| Check | Pass condition |
|---|---|
| Schema | `alembic_version` identical on source and target |
| Table inventory | Identical table and index lists (`pg_class` comparison) |
| Row counts | Exact match on every table |
| Content checksum | `md5(string_agg(...))` over a stable ordering of the PK and the business columns of the top 20 tables by row count, plus **all** of `app_user`, `role`, `role_permission`, `user_permission`, `auth_feature`, `auth_functionality` |
| Sequences / identity | Target `last_value` ≥ source for every sequence |
| Constraints | No `NOT VALID` constraints, no `INVALID` indexes ([17 §5.6](./17-tenant-fleet-data-access.md)) |
| Protocol tables | `outbox_message` with unsent rows carried over; `workflow_instance` leases expired so the new cluster can re-lease |
| Smoke | A synthetic read + a synthetic write + a login against the target through the normal stack |
| Storage | Object-storage prefix untouched (storage is regional, not cluster-bound) |

---

## 5. Data residency

### 5.1 Labelling

| Object | Label source |
|---|---|
| Tenant | `tenant_registry.data_region` — set at provision, **immutable** thereafter |
| Cluster | `tenant_cluster.residency_zone` |
| Object-storage bucket | One bucket (or prefix with a bucket-level location) per region |
| Backup chain | Per cluster, therefore per region |
| Warehouse schema | Per region (§6) |
| Log/trace backend | Per region; a global pane queries regional backends, it does not copy their contents |

Changing a tenant's region is **not** a move. It is an offboard-and-onboard with a new key ([16 §5](./16-tenant-lifecycle-and-control-plane.md)), because backups, logs, and derived data in the old region cannot follow it.

### 5.2 What must never leave a region

| Item |
|---|
| The tenant database and any copy, dump, snapshot, or replica of it |
| Physical and logical backups, and WAL archives |
| Object-storage objects under `{tenant_key}/`, including OCR staging files |
| Support clones ([16 §4.1](./16-tenant-lifecycle-and-control-plane.md)) |
| Logs, traces, and spans that carry tenant payload, user identifiers, or document content |
| Per-tenant warehouse rows prior to aggregation (§6) |
| Email/SMS message bodies rendered for a tenant, and provider webhooks carrying them |
| Field-encryption keys and the KMS key hierarchy for that tenant ([19 §4](./19-data-protection-and-compliance.md)) |
| Intelligence-worker requests and responses for that tenant |

### 5.3 What may leave a region

| Item | Condition |
|---|---|
| Control-plane routing metadata (`key`, `status`, `cluster_id`, `region`, `tier`, `schema_version`) | Routing only. **Decided:** this is replicated for a global operator view; it contains no customer data |
| Aggregated, k-anonymized counters | `k ≥ 25` tenants per published cell (§6) |
| Infrastructure metrics without tenant identity | Per [17 §8.2](./17-tenant-fleet-data-access.md), tenant is not a metric label anyway |
| Incident metadata (correlation ids, status codes, stack traces with no payload) | Redaction backstop applies ([20 §3.2](./20-reliability-dr-and-slos.md)) |
| Billing totals per tenant | Contractual necessity; amounts and counts only, no business records |

**Decided:** the operator console is one UI backed by per-region APIs. There is no global database holding every tenant's data for convenience.

### 5.4 Enforcement

1. The provisioner refuses a cluster whose `residency_zone` differs from the request (§3).
2. A nightly reconciler compares `tenant_registry.data_region` with the cluster's zone and with the storage bucket location; mismatch is **P1**.
3. Cross-region network policy denies database and storage traffic between region namespaces by default; exceptions are named, reviewed, and listed in the control map ([19 §12](./19-data-protection-and-compliance.md)).
4. The egress guard ([19 §8](./19-data-protection-and-compliance.md)) applies to warehouse and analytics exporters too.
5. Restore drills verify that a restore target is in the same region ([20 §11](./20-reliability-dr-and-slos.md)).

---

## 6. Cross-tenant fleet analytics

The business needs "how many documents per tenant per month", "which features are adopted", "benchmark this tenant against its segment". None of that may become a cross-tenant query against live tenant databases.

### 6.1 Pipeline (Decided)

```text
tenant DB  ──outbox (analytics.* message types)──►  regional collector
                                                          │
                                                          ▼
                                             regional warehouse (raw, per-tenant)
                                                          │  aggregation + k-anonymity
                                                          ▼
                                             regional warehouse (published marts)
                                                          │  k ≥ 25, no identity
                                                          ▼
                                                  global benchmark set
```

| Decision | Value |
|---|---|
| Source of truth for events | The **outbox** ([01 §9](./01-platform-architecture.md)). Analytics events are published in the same transaction as the business write, with message types prefixed `analytics.` |
| Why outbox, not CDC-by-default | It is already transactional, already payload-guarded, already tenant-tagged, and it does not require a replication slot per tenant database. A slot per tenant is a wraparound and WAL-retention hazard across 1 000 databases ([17 §7.3](./17-tenant-fleet-data-access.md)) |
| When logical replication **is** used | `large`/`dedicated` tenants where event volume makes outbox fan-out expensive, as an explicit per-tenant option with a monitored slot and a `wal_status` alert |
| Payload | Ids, codes, counts, timestamps, enum values. **Never** names, free text, document content, or any `regulated` column ([19 §2](./19-data-protection-and-compliance.md)) |
| Transport | Regional broker → regional collector → regional warehouse. No cross-region hop |
| Lateness | Events are at-least-once; the warehouse dedupes on `(tenant_id, event_id)` |
| Schema | Versioned event contracts; an unknown version lands in a quarantine table rather than being dropped |

### 6.2 Aggregation and anonymization rules

| Rule | Value |
|---|---|
| Tenant identity in the raw layer | `tenant_id` retained — needed for billing and for the tenant's own analytics |
| Tenant identity in published marts | Replaced with `HMAC-SHA256(per-region salt, tenant_id)` truncated to 16 bytes; the salt is rotated annually and never exported |
| Minimum cohort | A published cell must cover **≥ 25** tenants. Smaller cells are suppressed, not rounded |
| Complementary suppression | When suppressing one cell would let it be derived from the row/column totals, adjacent cells are suppressed too |
| Small-tenant distortion | Cohorts are segmented by size band so one huge tenant does not define a "benchmark" |
| No free text, ever | Free text cannot be anonymized reliably; it is excluded at the event-contract level and an exporter test enforces it |
| Retention | Raw events 13 months; published marts 5 years; both inside the region |
| Residency | Only the published, k-anonymized marts may be unioned across regions, and only for cells that satisfy `k ≥ 25` **within each contributing region** |

### 6.3 Who may query it — a separate RBAC surface

**Decided: warehouse access is never governed by tenant RBAC.** `auth_feature` / `auth_functionality` grants are per-tenant objects stored in the tenant database; using them to gate a cross-tenant dataset would mean a tenant administrator could grant themselves fleet-wide visibility.

| Surface | Audience | Governed by |
|---|---|---|
| Tenant's own analytics in main-web/admin-web | Tenant users | Tenant RBAC, filtered to their `tenant_id`, served by the platform API — not by a warehouse credential |
| Raw regional warehouse | Platform data engineers | Warehouse IAM roles in the operator identity domain; `platform.analytics.raw` |
| Published marts / benchmarks | Product, finance, support leadership | `platform.analytics.marts` |
| Per-tenant drill-down for support | Support engineers | `platform.analytics.tenant_drilldown`, time-boxed grant, ticket id required, **every query logged** |
| Ad-hoc SQL on raw | Nobody by default | Break-glass with two-person approval and a P-ticket |

Supporting rules: every warehouse query is logged with principal, statement, row count, and ticket reference, retained 2 years; access is reviewed quarterly; service accounts for the collector are write-only to the raw layer; no human credential has write access to published marts (they are produced by the pipeline only).

---

## 7. Admin surface

| Screen | Content | Functionality |
|---|---|---|
| Cluster list | Code, region, tier, status, tenants/capacity, storage fill, connection fill, Postgres major, maintenance window | `platform.clusters` (Read) |
| Cluster detail | Tenant list, headroom projection using the [17 §2.1](./17-tenant-fleet-data-access.md) formula, backup chain health, XID age | `platform.clusters` (Read) |
| Placement preview | Runs the §3 algorithm for a hypothetical tenant and shows the score per candidate | `platform.clusters` (Read) |
| Move tenant | Source/target, pre-flight results, scheduled window, live `move_state`, verification report, abort button | `platform.tenants.move` (Write) |
| Residency report | Tenants grouped by region with mismatch findings | `platform.compliance` (Read) |
| Cost view | §8 drivers per cluster and per tenant band | `platform.cost` (Read) |

---

## 8. Cost envelope

**Planning figures, not quotes.** Order-of-magnitude monthly cost for a managed-Postgres + Kubernetes deployment, used to sanity-check the architecture — if a design choice moves these by 2×, it needs a second look.

### 8.1 Per-tenant cost drivers

| Driver | Scales with | Note |
|---|---|---|
| Postgres compute | **Clusters**, not tenants | The dominant line. Density is the main cost lever |
| Postgres storage + IOPS | Tenant data volume | Per-tenant databases have per-database overhead (catalogs, indexes): budget **~30–80 MB floor** per empty tenant |
| Backup storage | Data volume × retention × change rate | WAL volume is driven by write churn; protocol tables dominate it ([17 §7](./17-tenant-fleet-data-access.md)) |
| Connections | **Resident tenants × replicas** | Mitigated by PgBouncer and sticky routing; otherwise forces bigger instances |
| Object storage | Documents per tenant | Usually the second-largest line for document-heavy tenants |
| Broker | Message volume | Shared |
| App compute (api/bff/workers) | Request and job volume | Shared, scales sub-linearly with tenants |
| Intelligence/OCR compute | Pages processed | Spiky; the main reason it is a separate host ([21 §7](./21-python-runtime-rules.md)) |
| Observability | Log/trace volume × retention | Grows with tenants **and** with telemetry verbosity; the cardinality rule exists partly for this ([17 §8.2](./17-tenant-fleet-data-access.md)) |
| Fleet operations | Migration wall-clock, maintenance windows | Engineering time, not infrastructure, and it grows linearly with tenants |

### 8.2 Envelope at three scales

Assumes `standard`-tier tenants at ~5 GB each, one region, HA (primary + standby + replica).

| | 100 tenants | 1 000 tenants | 5 000 tenants |
|---|---|---|---|
| Clusters | 1 | 5 | 25 |
| Postgres instance class | 8 vCPU / 64 GB ×3 | same ×15 | same ×75 |
| Tenant data | ~0.5 TB | ~5 TB | ~25 TB |
| Postgres compute + storage | ~$4 500 | ~$22 000 | ~$105 000 |
| Backups (35-day PITR) | ~$300 | ~$3 000 | ~$15 000 |
| PgBouncer + networking | ~$200 | ~$1 200 | ~$6 000 |
| App compute (api, bff, 3 workers) | ~$1 200 | ~$4 500 | ~$18 000 |
| Object storage | ~$150 | ~$1 500 | ~$7 500 |
| Broker + cache | ~$400 | ~$1 200 | ~$4 000 |
| Observability | ~$500 | ~$2 500 | ~$10 000 |
| **Total / month** | **~$7 250** | **~$36 000** | **~$166 000** |
| **Per tenant / month** | **~$73** | **~$36** | **~$33** |

Reading the curve: per-tenant cost falls steeply from 100 → 1 000 as fixed HA and platform costs amortize, then flattens, because beyond that point cost is dominated by data volume and cluster count, both linear in tenants. **There is no further economy of scale to wait for** — the levers are density (`capacity_tenants`), tier discipline (§4), retention, and observability volume.

A `dedicated` tenant costs roughly a whole cluster (~$900–1 500/month at the class above) and must be priced accordingly.

### 8.3 Cost attribution — **Good**

Not required for launch ([10](./10-base-capability-matrix.md)). Recorded so the data needed for it is not thrown away.

| Item | Intended shape |
|---|---|
| Direct metrics | Per-tenant database size, WAL bytes, object-storage bytes, request count, job seconds, OCR pages — all already emitted as analytics events (§6) |
| Shared-cost allocation | Cluster compute split by a weighted blend of database size, connection-seconds, and query time; app compute split by request count |
| Output | A monthly `tenant_cost_allocation` mart: `tenant_id`, `period`, driver breakdown, allocated total |
| Uses | Pricing validation, unprofitable-tenant detection, promotion triggers (§4), chargeback for internal tenants |
| Deliberately out of scope | Real-time cost in the tenant-facing UI; a billing system ([tenant_entitlement](./05-data-model-and-schema.md) covers quotas, not invoicing) |

---

## 9. Open items

| Item | Recommended default until decided |
|---|---|
| `capacity_tenants` of 200 | Keep 200 soft / 300 hard; revisit with real autovacuum and backup-window data ([016](../Decisions/016-tenant-placement-and-fleet-scale.md)) |
| Automatic rebalancing | Manual, operator-initiated moves only. An automatic mover that is wrong is a self-inflicted outage |
| Warehouse engine | Regional managed columnar warehouse; the pipeline contract (§6.1) is engine-neutral |
| Whether `trial` tenants get their own region-local cluster class | Yes, as written in §4 — revisit if trial volume is low |
| Per-region control-plane replication for the global operator view | Read-only replication of routing metadata only (§5.3) |

---

## Neighbor

- Tenant lifecycle and registry: [16](./16-tenant-lifecycle-and-control-plane.md)
- Connections, migrations, maintenance: [17](./17-tenant-fleet-data-access.md)
- Residency-bound keys and erasure: [19](./19-data-protection-and-compliance.md)
- Backup, PITR, DR regions: [20](./20-reliability-dr-and-slos.md)
