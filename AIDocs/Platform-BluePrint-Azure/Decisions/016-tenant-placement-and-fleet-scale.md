# 016 — Tenant placement and fleet scale envelope

**Status: Decided — target architecture for growth** (2026-11-17). **Amended by [017](./017-single-infrastructure-v1-scope.md):** v1 runs one cluster per region for up to 100 tenants. The envelope, placement, sharding, sticky-routing and multi-region rules below apply when the triggers in 017 D3 fire. Where this ADR and 017 disagree for v1, 017 wins.

Elaborated by [17-tenant-fleet-data-access.md](../PythonPlatform/17-tenant-fleet-data-access.md) (connections, migrations, maintenance) and [18-tenant-placement-residency-and-cost.md](../PythonPlatform/18-tenant-placement-residency-and-cost.md) (clusters, tiers, residency, cost). Lifecycle: [16](../PythonPlatform/16-tenant-lifecycle-and-control-plane.md). Backing ADR: [014](./014-python-postgres-backend-of-record.md).

## Context

[014](./014-python-postgres-backend-of-record.md) decided **database-per-tenant** on PostgreSQL. That decision was made for isolation, per-tenant restore, and per-tenant residency. It did not state **how many tenants** the design supports, and without that number the architecture cannot be checked against reality: every operational property of the platform — connection count, migration wall-clock, autovacuum behaviour, backup window, monitoring cardinality — scales with the tenant count, and several of them scale with the tenant count **multiplied by** replica count.

Three specific risks drove this ADR:

1. **Connections.** A naive "one pool per tenant per process" collapses at a few hundred tenants: 1 000 tenants × 5 connections × 2 processes × 6 replicas is 60 000 connections against a Postgres instance that comfortably serves a few hundred.
2. **Migrations.** Applying one schema change to 1 000 databases is an orchestration problem with partial failure as the normal case, not an exception.
3. **Silent per-database costs.** Each database carries its own XID horizon, its own catalog, its own autovacuum attention, and its own entry in every backup and monitoring query — including for tenants nobody is using.

A platform that does not name a target number ships a design validated at 5 tenants and discovers its limits with customers on it.

## Decision

### D1 — Supported envelope (the number this platform is designed for)

| Dimension | Design target | Hard limit before a redesign | What breaks past it |
|---|---|---|---|
| Tenant databases per **cluster** | **200** | **300** | Autovacuum launcher coverage, backup/restore window, PgBouncer pool count, `pg_stat_*` query cost, and the per-database XID monitoring loop ([17 §7](../PythonPlatform/17-tenant-fleet-data-access.md)) |
| Clusters per **region** | **25** | 40 | Fleet-migration wall-clock, operator cognitive load, cross-cluster coordination on a release |
| Tenants per **region** | **5 000** | 7 500 | Control-plane registry working set, fleet-run duration, incident blast radius |
| Regions | 2 at launch (`eu`, `us`); design admits more | — | Each region is independent by construction ([18 §5](../PythonPlatform/18-tenant-placement-residency-and-cost.md)) |
| **Total supported** | **10 000 tenants** across 2 regions | — | Beyond this, the control plane needs sharding and the fleet runner needs to become a distributed job system |
| Resident tenant engines per process | **150** (api), 64 (workers) | — | Memory and connection budget ([17 §1](../PythonPlatform/17-tenant-fleet-data-access.md)) |
| Fleet migration wall-clock, 1 000 tenants | **≤ 4 hours** at concurrency 8 | 8 hours | Past this a migration cannot fit in a business day with a human watching it |
| Largest single tenant | 500 GB on a shared cluster | — | Above this the tenant is promoted to `dedicated` ([18 §4](../PythonPlatform/18-tenant-placement-residency-and-cost.md)) |

**What this explicitly does not claim:** this is not a design for 100 000 tenants. A platform at that scale needs either shared-schema multi-tenancy with row-level isolation, or a sharded control plane with per-shard operations teams, or a managed per-tenant-database product that absorbs the operational cost. If the business trajectory points past 10 000 tenants, that is a **new ADR**, not a tuning exercise. The trigger is crossing **5 000** total tenants or **250** tenants on any cluster.

### D2 — The cluster is the unit of capacity

A **cluster** is one Postgres primary + synchronous standby + optional read replica, its PgBouncer pair (transaction and session listeners), its backup chain, and the tenant databases on it ([18 §1](../PythonPlatform/18-tenant-placement-residency-and-cost.md)). A tenant belongs to exactly one cluster; a cluster belongs to exactly one region. `tenant_cluster` in the control plane is the modelled record, and `tenant_registry.cluster_id` is a foreign key to it — placement is queryable data, not tribal knowledge.

### D3 — Placement policy

Placement is decided at provision by a capacity-and-residency scoring function, not by an operator picking a host ([18 §3](../PythonPlatform/18-tenant-placement-residency-and-cost.md)):

1. Filter by residency zone — **never** crossed, with no emergency exception.
2. Filter by cluster status `open`, matching Postgres major, and tier compatibility.
3. Filter by headroom: tenant count, projected connections (D4 formula), and storage all below **80 %**.
4. Score on remaining headroom; place on the best candidate.
5. No candidate → **409 `no_capacity_in_region`** plus an alert. Provisioning never creates infrastructure implicitly and never relaxes residency to find room.

Operator override is permitted with a recorded reason. Each region keeps at least one `open` cluster below 50 % fill.

### D4 — Connection budget is a calculated, enforced number

```text
per_host_peak = tenants_resident_per_process
              × (pool_size + max_overflow)
              × processes_per_replica
              × replicas
```

| Decision | Value |
|---|---|
| The budget is computed in CI | `tools/connection-budget` reads the deployment overlay and engine config; the build fails if peak exceeds **80 %** of PgBouncer `max_client_conn`, or if the projected server-side maximum exceeds **80 %** of Postgres `max_connections` ([17 §2.1](../PythonPlatform/17-tenant-fleet-data-access.md)) |
| Engines are a **bounded LRU cache** with idle disposal | An unbounded engine map is the single defect that would end this design |
| `pool_size = 1`, `max_overflow = 3` on `api` | Concurrency comes from the number of resident tenants, not from pool depth per tenant |
| **PgBouncer is mandatory** for the `api` path | Above roughly 20 tenants, direct connections are not viable |
| Transaction pooling requires PgBouncer ≥ 1.24 with `max_prepared_statements` > 0 (protocol-level prepared statements); the cache-off asyncpg settings are a fallback only for poolers without that support | Enforced by an architecture test, because the failure is intermittent and load-dependent ([17 §4.1](../PythonPlatform/17-tenant-fleet-data-access.md)) |
| Dispatcher, scheduler, migration runner do **not** use transaction pooling | They need session state, advisory locks, `LISTEN/NOTIFY`, or DDL ([17 §2.5](../PythonPlatform/17-tenant-fleet-data-access.md)) |
| **Sticky tenant routing above 300 tenants per region** | Consistent hash from tenant key to `api` replica (replication factor 2). Without it, engine cache hit rate collapses and connections grow with the total tenant count instead of the resident count |
| Autoscaling is capped by the budget | An HPA maximum that exhausts the pooler is an outage dressed as a scaling event ([21 §6](../PythonPlatform/21-python-runtime-rules.md)) |

### D5 — Migration orchestration is a control-plane job

| Decision | Value |
|---|---|
| Runner | A control-plane job, never a host-start side effect, never an API request ([17 §5.3](../PythonPlatform/17-tenant-fleet-data-access.md)) |
| Concurrency | **8** tenants in flight globally, **2** per cluster, batch claim of 25 with `FOR UPDATE SKIP LOCKED` |
| Resumable | State lives on the registry row (`schema_version`, `migration_state`, `migration_lease_owner`), not in runner memory |
| Partial failure is normal | Retry ×3 with back-off, then **quarantine**: that tenant keeps serving on its old schema and the run continues |
| Abort threshold | 5 % of claimed tenants failing, or 3 consecutive failures on one cluster, halts the run and pages |
| Ordering | Canary cohort → `trial` → `standard` → `large` → `dedicated`, cluster round-robin |
| **Expand/contract is a hard rule** | Deployed code tolerates schema N-1 and N; Expand and Contract are separate releases with a soak between them ([22 §2](../PythonPlatform/22-release-and-change-management.md)) |
| **Forward-only** | A bad migration is fixed by a new migration; data loss is recovered by PITR against a named restore point written before each tenant's migration ([20 §8](../PythonPlatform/20-reliability-dr-and-slos.md)) |
| Definition sync | Runs inside the same fleet operation, immediately after the schema step — **not** on host start ([17 §6](../PythonPlatform/17-tenant-fleet-data-access.md)) |

### D6 — Tenants move between clusters by a defined procedure

Rebalancing, tier promotion, major-version moves, and cluster evacuation all use one procedure: pre-flight → logical-replication copy → **read-only cutover window** (target < 120 s for `standard`) → verification against explicit checks → registry flip with cache invalidation → 72-hour source retention ([18 §4.1](../PythonPlatform/18-tenant-placement-residency-and-cost.md)). Every step before the registry flip is a no-op abort. Moves are operator-initiated; automatic rebalancing is deliberately not built.

### D7 — Operational properties that scale per-database are monitored per-database

| Property | Rule |
|---|---|
| XID wraparound | Monitored by iterating `pg_database` on every cluster, **including suspended and retired tenants** — an unused database can take down the instance ([17 §7.3](../PythonPlatform/17-tenant-fleet-data-access.md)) |
| Autovacuum | `autovacuum_max_workers = 8`, `autovacuum_naptime = 10s` at ≤ 200 databases; aggressive per-table settings on high-churn protocol tables, applied by the fleet runner so no tenant can miss them |
| Backups | **Physical** chain per cluster (covers all its databases) plus **logical** per-tenant dumps for granular restore ([20 §7](../PythonPlatform/20-reliability-dr-and-slos.md)) |
| Metrics | **Tenant is never a metric label.** Per-tenant questions are answered by trace exemplars, a bounded top-N job, or the warehouse ([17 §8.2](../PythonPlatform/17-tenant-fleet-data-access.md)) |
| Readiness | Never touches a tenant database. A single failing tenant database produces a tenant-scoped 503 and a per-tenant circuit breaker, never pod unreadiness ([20 §5](../PythonPlatform/20-reliability-dr-and-slos.md)) |

### D8 — Density follows tier, and tier is reviewed

`trial` (≤ 400/cluster), `standard` (≤ 200), `large` (≤ 50), `dedicated` (1) ([18 §4](../PythonPlatform/18-tenant-placement-residency-and-cost.md)). Promotion triggers are evaluated nightly and surfaced as operator tasks, never applied automatically. Noisy-neighbour controls — per-tenant rate limits, `max_db_connections`, `statement_timeout`, job concurrency caps — are applied **before** promotion is considered.

## Consequences

- Capacity planning is a calculation with named inputs, and it runs in CI. Connection exhaustion becomes a failed build rather than a 3 a.m. page.
- Sticky routing is required infrastructure above 300 tenants per region, which puts a requirement on the ingress or service mesh that must be in the deployment design from the start ([15](../PythonPlatform/15-deploy-infra-and-local-dev.md)).
- Fleet migration is a **first-class product surface** — admin screens, progress, quarantine handling, retry — not a script someone runs. It must be built in Wave A/C, not deferred ([06 §4](../PythonPlatform/06-improvements-and-launch-readiness.md)).
- Expand/contract and forward-only constrain how every feature touching the schema is written, for the life of the platform. Teams must be trained on it before the first migration, not after the first incident.
- Staging must run a **multi-tenant** fleet (≥ 50 synthetic tenants including one large one). A single-tenant staging environment cannot reproduce the three failure modes this ADR exists to prevent ([22 §6.2](../PythonPlatform/22-release-and-change-management.md)).
- Per-tenant cost falls steeply from 100 to 1 000 tenants and then flattens at roughly $30–40/tenant/month for a `standard` tenant ([18 §8](../PythonPlatform/18-tenant-placement-residency-and-cost.md)). A `dedicated` tenant costs roughly a whole cluster and must be priced accordingly.
- Residency is enforced at placement and reconciled nightly; it is never relaxed for capacity, even during a DR event.
- Load testing at **1 000 synthetic tenants** is the launch gate for the full envelope (v1 tests at 100 on one cluster — [017](./017-single-infrastructure-v1-scope.md)): measure connections, engine hit rate, migration wall-clock, and dispatcher lag against the numbers in D1 and D4 ([06 §3](../PythonPlatform/06-improvements-and-launch-readiness.md), [01 §14](../PythonPlatform/01-platform-architecture.md)).
- Crossing 5 000 total tenants or 250 tenants on any cluster opens a successor ADR rather than a configuration change.

## Rejected

- **Shared-schema / row-level-security multi-tenancy.** Reconsidered against the scale problem and rejected again: it solves connections and migrations at the cost of the isolation, per-tenant restore, and per-tenant residency that [014](./014-python-postgres-backend-of-record.md) chose database-per-tenant for. One missing predicate becomes a cross-tenant breach.
- **Declining to state a tenant ceiling.** A design with no stated envelope has an undiscovered one.
- **One Postgres instance per tenant.** Perfect isolation, and 1 000 instances to patch, back up, monitor, and pay for. Reserved for the `dedicated` tier only.
- **Direct connections without a pooler.** Arithmetically impossible past a few dozen tenants.
- **A permanent connection pool per tenant.** The defect that ends this architecture; engines are a bounded LRU cache.
- **Migrating the fleet on host start, or syncing definitions on host start.** Turns every deploy into a fleet-wide write storm and couples pod readiness to every tenant database.
- **Automatic tenant rebalancing between clusters.** An automatic mover that is wrong moves production data during a read-only window nobody approved.
- **Citus / sharded Postgres.** Solves a different problem (one huge logical database), not many isolated small ones.
- **A Kubernetes namespace or operator-managed Postgres per tenant.** Multiplies the control surface by the tenant count for isolation that separate databases already provide at these tiers.
- **Cross-region placement to absorb a capacity shortfall.** Residency is not a soft constraint.
