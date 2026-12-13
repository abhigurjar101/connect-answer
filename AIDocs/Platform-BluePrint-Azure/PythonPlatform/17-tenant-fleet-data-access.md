# 17 — Tenant fleet data access

**Status: Decided** (2026-11-17).  
Rules: [01 §6](./01-platform-architecture.md). Stack: [02 §2.2](./02-tech-stack-python-postgres-react.md). Registry: [16 §3](./16-tenant-lifecycle-and-control-plane.md). Scale envelope: [016](../Decisions/016-tenant-placement-and-fleet-scale.md).

> **v1 scope ([017](../Decisions/017-single-infrastructure-v1-scope.md)):** one cluster per region, ≤ 100 tenants. Built now: the bounded engine cache (§1), the connection-budget formula (§2.1, worked example A), engine defaults and role timeouts (§3), PgBouncer rules (§4) with **one** transaction listener, expand/contract and forward-only (§5.2, §5.5–5.7), a **sequential** migration runner with retry and quarantine (§5.3 simplified), definition sync (§6), autovacuum settings and the XID monitor (§7), and the cardinality rule (§8.2). Deferred to their 017 triggers: worked example B, sticky routing (§2.4), the session-mode listener (§2.5 — dispatcher and scheduler use a direct DSN), runner batching / per-cluster concurrency / throttling (§5.3), and the fleet admin screens beyond migration status (§9).

Database-per-tenant turns one connection pool into **N** connection pools and one migration into **N** migrations. This document is the contract that keeps that from becoming the thing that breaks the platform. Nothing is built yet.

---

## 1. Engine-per-tenant lifecycle

### The object

`TenantEngineCache` lives in `packages/data`. One instance per **process**. It maps `tenant_key → AsyncEngine` and is the only place an engine is created.

| Property | Decided value | Why |
|---|---|---|
| Eviction policy | **LRU**, bounded | An unbounded dict is a connection leak with extra steps |
| `max_engines` (api) | **150** per process | Cap × pool size is the connection budget (§2) |
| `max_engines` (workers) | **64** per process | Workers touch a shard, not the fleet |
| `max_engines` (migration runner) | **1** per concurrent slot | Engines are per-tenant and short-lived |
| `idle_dispose_after` | **300 s** | An idle tenant should not hold connections overnight |
| Sweeper interval | **30 s** | Background task; disposes idle engines, refreshes gauges |
| Disposal | `await engine.dispose()` after a **30 s** drain; in-flight sessions finish, no new checkouts | A hard dispose under load produces spurious 500s |
| Creation | Lazy, **single-flight** per tenant key (an `asyncio.Lock` per key) | 50 concurrent first-requests must create one engine, not 50 |
| Invalidation | On `tenant.invalidated:{key}` ([16 §6](./16-tenant-lifecycle-and-control-plane.md)), on credential rotation generation bump ([19 §6](./19-data-protection-and-compliance.md)), on cluster move ([18 §4](./18-tenant-placement-residency-and-cost.md)) | The engine holds a resolved DSN; the DSN can change under it |

**Decided:** eviction evicts the **engine**, never a live session. A session checked out from an evicted engine runs to completion against its connection; the engine object is disposed only once its checkout count reaches zero or the 30 s drain expires.

### Cold start

First request for a non-resident tenant pays, in order:

| Step | Typical cost (same region) |
|---|---|
| Registry resolve (cache hit) | < 1 ms |
| Registry resolve (cache miss) | 2–10 ms |
| Secret-store fetch of the credential (cache hit / miss) | < 1 ms / 5–30 ms |
| Engine construction | < 1 ms |
| First connection: TCP + TLS + auth through PgBouncer | **15–40 ms** |
| First connection: TCP + TLS + auth direct to Postgres | **25–80 ms** |
| **Total p95 first request penalty** | **~30–60 ms** |

Rules that follow from that number:

1. Cold start is **acceptable once**, not per request. If the engine hit rate for a host falls below **90 %**, the residency cap or the routing is wrong — fix routing (§2.4), do not raise the pool size.
2. Cold start must not be paid under a lock held across the whole request. The per-key creation lock covers engine construction only.
3. Tenants with an SLA that cannot absorb it (`dedicated` tier — [18 §4](./18-tenant-placement-residency-and-cost.md)) are **pinned**: pinned tenants are exempt from LRU eviction and idle disposal, and are pre-warmed on startup. Pinned count is capped at **20 %** of `max_engines`.
4. Pre-warming on process start is limited to pinned tenants. A process must not open 150 databases to become ready ([20 §5](./20-reliability-dr-and-slos.md)).

### Event-loop affinity

| Rule | Detail |
|---|---|
| One cache per event loop | An `AsyncEngine` and its asyncpg connections are bound to the loop that created them. Sharing across loops produces `got Future attached to a different loop` |
| Never create before a fork | With Gunicorn, **`preload_app` must be off** for anything that opens sockets, and engines are created in the worker after fork. A forked asyncpg connection is a shared socket and will corrupt both sides |
| No module-level engine | The cache is created in the host's lifespan/startup hook and stored on app state, never as an import-time global |
| Threads | No engine is used from a thread other than its loop's. CPU offload passes **data**, not sessions ([21 §4](./21-python-runtime-rules.md)) |
| Tests | Each test event loop gets its own cache; a session-scoped engine fixture across function-scoped loops is forbidden |

### Api process vs worker process

| Aspect | `api` / `bff` | `continuous_worker` / `scheduler` / `workflow_worker` | Fleet migration runner |
|---|---|---|---|
| Which tenants | Whoever calls; bounded by sticky routing (§2.4) | Only the tenants in this worker's **shard** ([08 §5](./08-hosts-modules-and-runtime.md)) | One tenant per slot, in sequence |
| Residency | Many, short-lived, LRU churn expected | Few, long-lived, churn is a bug | One, disposed immediately |
| `max_engines` | 150 | 64 | 1 per slot |
| Pool | `AsyncAdaptedQueuePool`, `pool_size=1` | `AsyncAdaptedQueuePool`, `pool_size=1` | **`NullPool`** |
| Connection route | PgBouncer **transaction** mode | PgBouncer **session** mode (dispatcher/scheduler) | **Direct DSN** |
| Idle dispose | 300 s | 900 s | immediate |
| Cold start tolerance | Must be rare | Irrelevant (amortized over a long run) | Expected and budgeted |
| Statement timeout | 15 s | 120 s | per §5.5 |

**Decided:** a worker never iterates the whole fleet on a timer. The dispatcher asks the Platform DB's `tenant_work_item` which of *its* tenants have due work and opens only those ([01 §9](./01-platform-architecture.md), [05 §11](./05-data-model-and-schema.md)).

---

## 2. Connection budget

### 2.1 Formula

```text
per_host_peak =  tenants_resident_per_process
              × (pool_size + max_overflow)
              ×  processes_per_replica
              ×  replicas

per_host_steady = tenants_resident_per_process
              ×  pool_size
              ×  processes_per_replica
              ×  replicas

fleet_client_connections = Σ per_host  (api, bff, continuous_worker,
                                        scheduler, workflow_worker,
                                        migration runner, intelligence)
```

Both numbers matter. **Steady** is what Postgres or PgBouncer holds at rest. **Peak** is what a traffic spike demands in one second, and it is the number that must fit inside `max_client_conn`.

`tenants_resident_per_process = min(max_engines, tenants_reaching_this_process_within_idle_dispose_after)`.

**Decided:** this formula is written into a capacity script (`tools/connection-budget`) that reads the deployment overlay and the engine config and fails CI if the computed peak exceeds 80 % of the configured `max_client_conn`, or if the computed PgBouncer server-side maximum exceeds 80 % of Postgres `max_connections`. A connection ceiling discovered in production is an outage; discovered in CI it is a config edit.

### 2.2 Worked example A — 100 tenants, 1 cluster

Deployment: `api` 3 replicas × 2 processes, `continuous_worker` 2 replicas, `scheduler` 1, `workflow_worker` 2, migration runner idle. All 100 tenants fit under `max_engines`, so residency is the full set.

| Host | Resident/proc | pool | ovf | proc | repl | Steady | Peak |
|---|---|---|---|---|---|---|---|
| `api` | 100 | 1 | 3 | 2 | 3 | **600** | **2 400** |
| `continuous_worker` | 50 (shard) | 1 | 1 | 1 | 2 | 100 | 200 |
| `scheduler` | 100 | 1 | 1 | 1 | 1 | 100 | 200 |
| `workflow_worker` | 50 (shard) | 1 | 1 | 1 | 2 | 100 | 200 |
| migration runner | 8 slots | 1 | 0 | 1 | 1 | 0 | 8 |
| **Total client connections** | | | | | | **900** | **3 008** |

**Direct to Postgres: not viable.** 3 008 backends × ~7 MB ≈ 21 GB of backend memory and a context-switch storm. Postgres `max_connections` is practically capped around 500–1 000 on a normal instance.

**Through PgBouncer:**

| Setting | Value | Note |
|---|---|---|
| `max_client_conn` | **4000** | ≥ peak 3 008 + headroom |
| `default_pool_size` | **3** | Per `(database, user)` pair |
| `min_pool_size` | **0** | Idle tenants hold nothing |
| `reserve_pool_size` / `reserve_pool_timeout` | 2 / 3 s | Burst relief |
| `max_db_connections` | **10** | Per tenant database; one tenant cannot starve the cluster |
| Server-side worst case | 100 dbs × 3 = **300** (transaction pools) + ~60 session-mode | All 100 tenants simultaneously busy |
| Postgres `max_connections` | **500** | 300 + 60 + replicas/monitoring/migrations + 10 superuser reserve |

Verdict: comfortable. One PgBouncer pair (active/active behind a service) is enough.

### 2.3 Worked example B — 1 000 tenants, 5 clusters × 200

Deployment per region: `api` 6 replicas × 2 processes with **sticky tenant routing** (§2.4), `continuous_worker` 5 replicas (one shard per cluster), `scheduler` 2, `workflow_worker` 4. Engine `max_engines` 150; measured active-within-300 s fraction assumed **30 %**.

Each `api` replica owns ~1 000 × 2 ÷ 6 ≈ **333** tenants (hash ring with replication factor 2). Resident = min(150, 333 × 30 %) = **100**.

| Host | Resident/proc | pool | ovf | proc | repl | Steady | Peak |
|---|---|---|---|---|---|---|---|
| `api` | 100 | 1 | 3 | 2 | 6 | **1 200** | **4 800** |
| `continuous_worker` | 64 | 1 | 1 | 1 | 5 | 320 | 640 |
| `scheduler` | 64 | 1 | 1 | 1 | 2 | 128 | 256 |
| `workflow_worker` | 64 | 1 | 1 | 1 | 4 | 256 | 512 |
| migration runner | 8 slots | 1 | 0 | 1 | 1 | 0 | 8 |
| **Total** | | | | | | **1 904** | **6 216** |

Spread across 5 clusters, **per cluster**: ~1 243 peak client connections, 200 tenant databases.

| Per-cluster setting | Value |
|---|---|
| PgBouncer `max_client_conn` | **2 000** |
| `default_pool_size` | **3** |
| `max_db_connections` | **8** |
| Server-side worst case | 200 × 3 = **600** transaction + ~120 session |
| Postgres `max_connections` | **800** |
| PgBouncer processes | **2** per cluster (PgBouncer is single-threaded; `so_reuseport` with 2–4 processes, or a sidecar per host) |

**Without sticky routing**, every replica may be asked for any of 1 000 tenants. With `max_engines = 150` and roughly uniform access, the engine hit rate collapses to ≈ 15 % and 85 % of requests pay a 30–60 ms cold start, while eviction churn multiplies PgBouncer connection setup. That is the entire justification for §2.4.

**What the numbers say:** connections scale with *resident tenants × replicas*, **not** with total tenants — provided residency is bounded and routing is sticky. Break either property and the budget grows linearly with the tenant count and the platform stops at a few hundred tenants. See [016](../Decisions/016-tenant-placement-and-fleet-scale.md).

### 2.4 Sticky tenant routing (Decided above 300 tenants per region)

| Rule | Detail |
|---|---|
| Mechanism | Ingress routes on the resolved tenant key: consistent hash → replica, replication factor **2** for failover |
| Implementation | Ingress/service-mesh hash on a `X-Tenant-Key` header set by the edge after resolution, or a small router host. Not a client concern |
| Fallback | If the preferred replicas are unhealthy, any replica serves (correctness is unaffected; only the engine hit rate suffers) |
| Not sharding | Every replica *can* serve every tenant. Stickiness is a cache-locality optimization, never an authorization boundary |
| Workers | Already partitioned by shard; they do not use the ring |

### 2.5 Hosts, pooling mode, and timeouts

| Host | Route to Postgres | Mode | Why |
|---|---|---|---|
| `api` | PgBouncer | **transaction** | Highest connection multiplier; short transactions; no session state |
| `bff` | PgBouncer | transaction | Platform/control-plane reads only |
| `continuous_worker` (dispatcher) | **v1: direct DSN** · growth: PgBouncer **session** | session | Uses `LISTEN/NOTIFY` wake-ups and session advisory locks for shard ownership. One dispatcher process in v1 holds few connections, so a second PgBouncer listener is not worth running yet ([017](../Decisions/017-single-infrastructure-v1-scope.md)) |
| `continuous_worker` (handlers) | PgBouncer | transaction | Plain transactional work |
| `scheduler` | **v1: direct DSN** · growth: PgBouncer **session** | session | Advisory-lock based leader election and `LISTEN` for due-work wake-ups |
| `workflow_worker` | PgBouncer | transaction | Leases are **table rows** (`lease_owner`, `lease_expires_at`), not session locks — so transaction mode is safe |
| Fleet migration runner | **Direct DSN** | — | DDL, `CREATE INDEX CONCURRENTLY`, `SET LOCAL`/session GUCs, `ALTER DATABASE` |
| Provisioner | **Direct DSN** | — | `CREATE DATABASE` / `CREATE ROLE` cannot run in a pooled transaction |
| Backup / monitoring | Direct DSN | — | Separate role, separate `max_connections` reserve |
| `intelligence` | no database | — | Receives storage keys and returns metadata ([01 §3](./01-platform-architecture.md)) |

**Decided:** the dispatcher and scheduler get a *separate* PgBouncer listener in session mode on a different port. Mixing modes on one listener is a configuration accident waiting to happen.

---

## 3. Engine configuration defaults

### 3.1 SQLAlchemy / asyncpg

| Setting | `api` | workers | migration runner | Note |
|---|---|---|---|---|
| `pool_size` | **1** | 1 | — (`NullPool`) | Concurrency comes from the number of resident tenants, not from depth per tenant |
| `max_overflow` | **3** | 1 | — | Absorbs a burst on one tenant |
| `pool_timeout` | **5 s** | 10 s | — | Exceeded → **503** `tenant_database_busy`, never an unbounded wait |
| `pool_recycle` | **900 s** | 900 s | — | Must be **below** PgBouncer `server_lifetime` (3600 s) and below any LB idle timeout |
| `pool_pre_ping` | **True** | True | — | One cheap round trip beats a 500 on a stale socket after a failover |
| `pool_reset_on_return` | `rollback` (default) | same | — | |
| `echo` | False everywhere | | | SQL logging is a redaction hazard ([19 §2](./19-data-protection-and-compliance.md)) |

```python
engine = create_async_engine(
    dsn,                                  # no password in the DSN; injected from the secret store
    pool_size=1,
    max_overflow=3,
    pool_timeout=5,
    pool_recycle=900,
    pool_pre_ping=True,
    connect_args={
        # PgBouncer >= 1.24 with max_prepared_statements > 0 tracks protocol-level
        # prepared statements, so asyncpg keeps its statement cache (§4.1).
        "prepared_statement_name_func": lambda: f"__ng_{uuid4().hex}__",
        "command_timeout": 20,                  # transport-level backstop above statement_timeout
        "ssl": tls_context,                     # verify-full — see 19 §3
    },
)
```

### 3.2 Mandatory server-side timeouts

**Decided: set these on the role, not as connection startup parameters.** PgBouncer rejects unknown startup parameters unless they are added to `ignore_startup_parameters` / tracked parameters, and a tracked parameter becomes part of the server-pool key, fragmenting the pool. Setting them on the role applies them to every connection through every path, including `psql`.

```sql
ALTER ROLE t_acme_app IN DATABASE t_acme SET statement_timeout = '15s';
ALTER ROLE t_acme_app IN DATABASE t_acme SET lock_timeout = '3s';
ALTER ROLE t_acme_app IN DATABASE t_acme SET idle_in_transaction_session_timeout = '15s';
ALTER ROLE t_acme_app IN DATABASE t_acme SET idle_session_timeout = '0';  -- pooler owns idle
ALTER ROLE t_acme_app IN DATABASE t_acme SET jit = 'off';
```

| Setting | api role | worker role | migration role | Rationale |
|---|---|---|---|---|
| `statement_timeout` | **15 s** | **120 s** | **0** (per-statement `SET LOCAL` instead) | A request that needs > 15 s is a report, and reports are jobs ([21 §5](./21-python-runtime-rules.md)) |
| `lock_timeout` | **3 s** | **5 s** | **3 s** (with retry — §5.6) | Never block behind a long transaction |
| `idle_in_transaction_session_timeout` | **15 s** | **60 s** | **300 s** | An abandoned open transaction blocks vacuum fleet-wide |
| `idle_session_timeout` | 0 | 0 | `600 s` | The pooler, not Postgres, reclaims idle app sessions |
| `jit` | off | off | off | JIT costs more than it saves on OLTP shapes |

Per-request override is `SET LOCAL statement_timeout = '…'` **inside** the transaction — never a bare `SET`, which leaks across a transaction-pooled connection (§4).

Applied at provision time and re-applied by the fleet runner so a new tenant can never miss them.

---

## 4. asyncpg + PgBouncer transaction pooling

### 4.1 Prepared statements

asyncpg implements every query as a **server-side prepared statement** and caches them per connection. Behind transaction pooling, connection N+1 is a different backend, so the cached statement name does not exist → `prepared statement "__asyncpg_stmt_1__" does not exist`. Worse, two app connections multiplexed onto one backend can collide on the same generated name → `prepared statement "__asyncpg_stmt_1__" already exists`.

**Decided (updated 2026-11-17):** PgBouncer 1.21+ tracks **protocol-level** prepared statements in transaction mode when `max_prepared_statements` is above zero. It re-prepares a statement on whichever backend serves the next transaction, which removes both failures above.

1. **Required:** PgBouncer **≥ 1.24** with `max_prepared_statements = 200` on every transaction-mode listener (§4.3).
2. asyncpg keeps its statement cache **on** (default `statement_cache_size`), and the SQLAlchemy dialect keeps its own. Queries get the planning benefit of prepared statements again.
3. `prepared_statement_name_func` still returns a **globally unique** name (UUID-based), as cheap insurance against name collisions between multiplexed clients.
4. SQL-level `PREPARE` / `DEALLOCATE` and asyncpg's explicit `Connection.prepare()` stay **banned** — PgBouncer tracks only protocol-level statements.
5. **Fallback** for a managed pooler that does not track prepared statements: `statement_cache_size=0` and `prepared_statement_cache_size=0`, at the cost of parse/plan on every execution.
6. An architecture test asserts the pooler version / setting (or the fallback settings) for every engine factory. A mismatch produces an intermittent production failure under load and a clean local test run — exactly the defect class that reaches customers.

### 4.2 What transaction pooling forbids

| Forbidden | Why | Use instead |
|---|---|---|
| `LISTEN` / `NOTIFY` | The listening backend is handed to another client between transactions | Session-mode listener in the dispatcher/scheduler, or broker messages ([08](./08-hosts-modules-and-runtime.md)) |
| Session advisory locks (`pg_advisory_lock`) | Released on a backend the caller no longer owns; leaks the lock | `pg_advisory_xact_lock` (transaction-scoped), or a lease row |
| `SET` / `RESET` outside a transaction | Leaks the GUC to the next client on that backend | `SET LOCAL` inside the transaction |
| `WITH HOLD` cursors | Live beyond their transaction | Keyset pagination, or `yield_per` inside one transaction ([21 §5](./21-python-runtime-rules.md)) |
| `CREATE TEMP TABLE` reused across transactions | Temp schema belongs to the backend | CTEs, `UNNEST` of arrays, or a real table |
| SQL-level `PREPARE` / `Connection.prepare()` | Not tracked by the pooler (§4.1) | Protocol-level statements via the normal driver path |
| `SET ROLE` as a persistent identity | Leaks to the next client | A dedicated role per tenant database |
| `DISCARD ALL` as a cleanup habit | PgBouncer runs its own reset; explicit `DISCARD` thrashes the pool | Nothing |
| `PREPARE TRANSACTION` / 2PC | Not supported by the pooler | Outbox ([01 §9](./01-platform-architecture.md)) |
| Session-level `application_name` changes per request | Becomes part of pool identity, fragments pools | Set once per role/host; put the tenant in `SET LOCAL` or in telemetry, not in `application_name` |

An architecture test greps module and package code for `pg_advisory_lock(`, `LISTEN `, `CREATE TEMP TABLE`, and bare `SET ` in SQL text and fails outside the allow-listed session-mode packages.

### 4.3 PgBouncer settings that matter here

| Setting | Transaction listener | Session listener |
|---|---|---|
| `pool_mode` | `transaction` | `session` |
| `max_client_conn` | per §2 | 500 |
| `default_pool_size` | 3 | 2 |
| `max_db_connections` | 8–10 | 4 |
| `server_lifetime` | 3600 s | 3600 s |
| `server_idle_timeout` | 60 s | 120 s |
| `query_wait_timeout` | **10 s** (must exceed app `pool_timeout`) | 30 s |
| `max_prepared_statements` | **200** (PgBouncer ≥ 1.24) | 200 |
| `ignore_startup_parameters` | `extra_float_digits,options` | same |
| `auth_type` / `auth_query` | SCRAM + `auth_query` against the tenant database | same — makes credential rotation poolable ([19 §6](./19-data-protection-and-compliance.md)) |
| `application_name_add_host` | on | on |

---

## 5. Fleet migrations

### 5.1 Registry columns (owned by this document)

Added to `tenant_registry` ([16 §3](./16-tenant-lifecycle-and-control-plane.md)):

| Column | Values / shape |
|---|---|
| `schema_version` | Alembic revision id currently applied to the tenant database |
| `migration_state` | `pending` \| `running` \| `current` \| `failed` \| `quarantined` |
| `last_migration_at` | `TIMESTAMPTZ` of the last successful or failed attempt |
| `last_migration_error` | Redacted, truncated to 4 000 chars |
| `migration_attempts` | `SMALLINT`, reset on success |
| `migration_lease_owner` / `migration_lease_expires_at` | So two runner instances cannot touch one tenant |
| `target_schema_version` | Set by the operator when a cohort is being rolled forward |

`schema_version` is also written **inside** the tenant database (Alembic's `alembic_version`). The registry copy is a cache for planning; the in-database value is the truth, and the runner reconciles them at claim time. A divergence is a P2 alert.

### 5.2 Expand / contract is a hard rule

**Decided:** deployed application code must run correctly against schema **N-1 and N**. No exception, because at any moment during a fleet roll some tenants are on N-1 and some on N, and a lagging tenant may stay on N-1 for days.

| Phase | Allowed | Forbidden |
|---|---|---|
| **Expand** (release R) | Add nullable column, add table, add index, add constraint `NOT VALID`, add new enum value, backfill in batches, dual-write | Anything that breaks R-1 code |
| **Transition** (release R+1) | Read new, keep writing both; make column `NOT NULL` after backfill via `VALIDATE CONSTRAINT` | Dropping the old shape |
| **Contract** (release R+2, separate deploy) | Drop old column, drop old table, drop old index, remove dual-write | Running in the same deploy as Expand |

Banned outright, in any phase: `ALTER TABLE … RENAME COLUMN`, `RENAME TABLE`, type changes that rewrite a table during business hours, `ALTER COLUMN … TYPE` without a compatible-cast analysis. Renames are expressed as add → backfill → switch → drop.

Enforcement: a CI check parses each new Alembic revision's operations and fails the build on a banned operation unless the revision carries an explicit `# contract-phase: R+2` marker and a reviewer approval. Full release wiring: [22 §2](./22-release-and-change-management.md).

### 5.3 The fleet migration runner

A control-plane job (not an Api route, not a host-start side effect).

| Property | Decided value |
|---|---|
| Unit of work | One tenant: claim lease → open **direct** engine → `alembic upgrade head` → definition sync (§6) → record version → dispose engine |
| Claim | `UPDATE tenant_registry SET migration_lease_owner=…, migration_lease_expires_at=now()+interval '15 min' WHERE id IN (SELECT … FOR UPDATE SKIP LOCKED LIMIT :batch)` |
| Batch size | **25** tenants claimed per round |
| Global concurrency | **8** tenants in flight |
| Per-cluster concurrency | **2** — one cluster must not be saturated while others idle, and DDL is I/O-heavy |
| Throttle | Pause between rounds (`inter_batch_delay`, default 2 s); automatic back-off if cluster CPU > 70 % or replication lag > 10 s |
| Resumability | State is in the registry row, not in runner memory. Kill the runner at any point and restart; it re-claims `pending`/expired-lease rows |
| Ordering | `tier` ascending (`trial` → `standard` → `large` → `dedicated`), then cluster round-robin. Canary first: an explicit cohort of ≤ 5 internal tenants must reach `current` and soak for a configured period before the rest are claimed |
| Retry | Attempts 1–3 with exponential back-off (1 min, 5 min, 15 min) |
| Quarantine | After attempt 3 → `migration_state = quarantined`, lease released, **no further automatic attempts**, P2 alert. The tenant keeps serving on its old schema |
| Abort | A configurable failure-rate threshold (default: **5 %** of claimed tenants, or 3 consecutive failures in one cluster) halts the run and pages |
| Dry run | `--plan` prints the per-tenant revision path and the estimated lock profile without executing |
| Idempotence | Re-running against a tenant already at head is a no-op that still re-applies role GUCs (§3.2) and definition sync |
| Control-plane dependency | Refuses to start if the control plane is unavailable; an in-flight run stops claiming ([16 §6](./16-tenant-lifecycle-and-control-plane.md)) |

Observability for a run: tenants claimed / succeeded / failed / quarantined, wall-clock, p95 per-tenant duration, and the §8 lag gauge.

### 5.4 Version skew — how the app behaves against a lagging tenant

| Tenant `schema_version` vs app | Behavior |
|---|---|
| `== head` | Normal |
| `== head - 1` (within the declared N-1 window) | **Normal.** This is the designed state during a roll. No warning, no degraded mode — that is the whole point of expand/contract |
| Older than the app's `min_supported_schema_version` | **503** `tenant_schema_unsupported` on every tenant-scoped route, P1 alert, tenant listed on the fleet dashboard. The app does **not** attempt to self-migrate |
| Newer than the app knows (rollback of app, not schema) | **Normal** — expand/contract guarantees the newer schema is additive and R-1 code still runs. This is what makes app rollback safe ([22 §4](./22-release-and-change-management.md)) |
| `migration_state = quarantined` | Serve normally on the old schema; surface a banner in admin-web; block the tenant from cohorts that require the new feature ([22 §5](./22-release-and-change-management.md)) |

`min_supported_schema_version` is a build-time constant in the app image, asserted against the oldest revision the code tolerates. The engine-acquire path reads `schema_version` from the already-cached registry record — **no extra query per request**.

### 5.5 Forward-only (Decided) and recovery

**Decided:** migrations are **forward-only**. A bad migration is fixed by a new migration, not by `alembic downgrade`.

Reasons: a downgrade that has to undo a backfill is lossy; a downgrade tested against an empty dev database is not tested; and across a fleet, a partial roll means some tenants would downgrade and some would not, producing three live schema versions instead of two.

| Failure | Recovery |
|---|---|
| Migration failed mid-way, transactional DDL rolled back | Fix forward; tenant is still on N-1 |
| Migration succeeded but is semantically wrong, no data lost | New migration in the next release |
| Data destroyed or corrupted by a migration | **PITR** to just before the migration for that tenant only ([20 §10](./20-reliability-dr-and-slos.md)); writes after that point are reconciled from the outbox/audit trail or accepted as lost per the RPO tier |
| Index left `INVALID` by a failed `CREATE INDEX CONCURRENTLY` | §5.6 reconciliation step drops and rebuilds |

**Open:** whether `downgrade()` bodies should be written at all. **Recommended default until decided:** write `downgrade()` only for pure-DDL, non-lossy revisions, mark lossy ones `raise NotImplementedError`, and never wire a downgrade path into the fleet runner. Reversal trigger: a regulator or customer contract requiring a demonstrable schema rollback procedure.

### 5.6 `CREATE INDEX CONCURRENTLY` inside Alembic

`CREATE INDEX CONCURRENTLY` cannot run inside a transaction block, and Alembic wraps each migration in one by default.

```python
# db/postgres/tenant/migrations/versions/20261201_add_doc_created_idx.py
revision = "a1b2c3d4"
down_revision = "9f8e7d6c"

def upgrade() -> None:
    # autocommit_block() exits the migration transaction for the duration of the block
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_document_item_created_at "
            "ON document_item (created_at DESC)"
        )

def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_document_item_created_at")
```

Required supporting rules:

1. `env.py` sets `transaction_per_migration=True` so one `autocommit_block` does not abandon unrelated DDL in the same run.
2. The runner connects with the **direct DSN** (§2.5). `autocommit_block` behind a transaction pooler is unsafe.
3. A concurrent build can fail and leave an `INVALID` index that silently costs writes and is never used by the planner. Every migration run ends with a reconciliation query, and the runner drops and rebuilds what it finds:

```sql
SELECT n.nspname, c.relname
FROM pg_index i
JOIN pg_class c ON c.oid = i.indexrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE NOT i.indisvalid;
```

4. `IF NOT EXISTS` is mandatory so a retry after a transient failure is safe.
5. A concurrent build waits for all transactions older than itself. The runner refuses to start a concurrent build on a tenant with a transaction older than **60 s** (`pg_stat_activity`), and retries later.
6. Concurrent builds count against the per-cluster concurrency limit at **2×** weight — they are the most I/O-expensive thing the runner does.

### 5.7 Long-lock avoidance patterns

Every pattern below assumes `lock_timeout = 3s` plus a retry loop (up to 10 attempts with jittered back-off). Failing fast and retrying is always better than queuing behind a long read and blocking every subsequent query on the table.

| Goal | Safe pattern |
|---|---|
| Add a column | `ADD COLUMN … NULL` (no default, or a **non-volatile** default — PG 11+ stores it in the catalog without a rewrite). Never `ADD COLUMN … NOT NULL DEFAULT <volatile>` |
| Make a column `NOT NULL` | `ADD CONSTRAINT ck_x CHECK (col IS NOT NULL) NOT VALID` → backfill in batches → `VALIDATE CONSTRAINT` (`SHARE UPDATE EXCLUSIVE`, no table scan lock) → `SET NOT NULL` (PG 12+ uses the validated constraint as proof) → drop the check |
| Add a foreign key | `ADD CONSTRAINT … NOT VALID` → `VALIDATE CONSTRAINT` in a second statement |
| Add a unique constraint | `CREATE UNIQUE INDEX CONCURRENTLY` → `ADD CONSTRAINT … USING INDEX` |
| Backfill | Batches of 1 000–5 000 rows keyed on the PK, committed per batch, with a sleep between batches and an abort if replication lag > 10 s |
| Drop a column | Contract phase only; `DROP COLUMN` is catalog-only and cheap, but still take the lock with `lock_timeout` |
| Change a column type | Add new column → dual-write → backfill → switch reads → drop old. Never in-place on a large table |
| Retention | `DETACH PARTITION` + `DROP TABLE`, never a mass `DELETE` ([05 §2](./05-data-model-and-schema.md)) |
| Any `ACCESS EXCLUSIVE` DDL | Outside peak hours per cluster-local time, announced in the release plan ([22 §3](./22-release-and-change-management.md)) |

---

## 6. Definition sync runs through the fleet runner

**Decided:** definition sync — `auth_feature` / `auth_functionality` ([09 §4](./09-security-and-rbac.md)), `setting_definition`, `feature_definition`, `type_ref` / `status_ref` — is an operation of the **fleet runner**, executed as the step immediately after `alembic upgrade head` for a tenant. It does **not** run on host start.

| Why | Consequence of the old "sync on start" shape |
|---|---|
| A host start would open and write every tenant database | 1 000 databases × every pod restart; a rolling deploy becomes a fleet-wide write storm |
| Readiness would depend on every tenant database | One sick tenant makes every pod unready ([20 §5](./20-reliability-dr-and-slos.md)) |
| Writes would race between replicas | Concurrent upserts on the same definition rows across pods |
| There would be no record of what synced | `migration_state` / `last_migration_at` give one |

Sync semantics:

| Rule | Detail |
|---|---|
| Direction | Code → database. Definitions are declared in module contracts; the database is the projection |
| Operation | Upsert by `code`; **never delete**. A definition that disappears from code is marked `is_active = false` |
| Admin-authored rows | Values (`setting_value`, `feature_value`, grants) are never touched. Only definitions |
| Failure | Fails the tenant's migration operation → attempts/quarantine per §5.3. A tenant with a half-synced catalog is a security problem, not a cosmetic one |
| Drift detection | A nightly job compares code definitions to each tenant's rows and reports drift without writing (sync itself stays an explicit operation) |
| Local dev | `tools/start-dev` runs provision + sync for the demo tenant explicitly, which is why it works locally without a start-time hook |

This document is the single statement of the rule. [01 §5](./01-platform-architecture.md), [03 §7](./03-repository-structure.md), and [09 §4](./09-security-and-rbac.md) state it in their own terms and point here; if any of them ever disagrees, this page wins.

---

## 7. Autovacuum, bloat, and fleet maintenance

Database-per-tenant multiplies every maintenance concern by N, and the high-churn protocol tables ([05 §8](./05-data-model-and-schema.md)) are the ones that hurt: `outbox_message`, `inbox_message`, `idempotency_record`, `user_session`, `notification_item`, `webhook_delivery`, `workflow_instance`. These are insert → update-a-few-times → delete tables, which is the worst possible bloat profile under default settings (default `autovacuum_vacuum_scale_factor = 0.2` means a 1 M-row table waits for 200 k dead tuples).

### 7.1 Per-table settings (applied by the fleet runner on every tenant)

```sql
ALTER TABLE outbox_message SET (
  autovacuum_vacuum_scale_factor   = 0.01,
  autovacuum_vacuum_threshold      = 1000,
  autovacuum_vacuum_cost_delay     = 2,
  autovacuum_vacuum_cost_limit     = 2000,
  autovacuum_analyze_scale_factor  = 0.02,
  autovacuum_analyze_threshold     = 1000,
  fillfactor                       = 85
);
```

| Table group | `scale_factor` | `fillfactor` | Note |
|---|---|---|---|
| `outbox_message`, `inbox_message`, `idempotency_record` | 0.01 | 85 | Claim/ack updates; HOT updates need free space |
| `user_session`, `workflow_instance` | 0.02 | 90 | Lease and revoke updates |
| `notification_item`, `webhook_delivery` | 0.02 | 90 | Partitioned; settings applied per partition |
| `audit_entry`, `field_change` | 0.05 | 100 | Append-only; vacuum is for freezing, not dead tuples |
| Reference/config tables | default | default | Tiny |

Index columns used only for claiming (`status`, `due_at`) get **partial** indexes (`WHERE status = 'pending'`) so the hot index stays small and HOT updates are not defeated.

### 7.2 Cluster settings (per Postgres instance hosting many tenant databases)

| Setting | Value at ≤ 200 databases | Why |
|---|---|---|
| `autovacuum_max_workers` | **8** | The launcher starts at most one worker per database at a time; with 200 databases the default 3 starves the fleet |
| `autovacuum_naptime` | **10 s** | The launcher visits each database roughly every `naptime`; at 200 databases the default 60 s means a database waits minutes to be considered |
| `autovacuum_vacuum_cost_limit` | **3000** | Raise the global throttle; per-table limits override where needed |
| `maintenance_work_mem` | **1 GB** | Per autovacuum worker — budget `max_workers × maintenance_work_mem` against instance RAM, so 8 GB reserved |
| `autovacuum_work_mem` | 512 MB | Bound workers separately from manual maintenance |
| `autovacuum_freeze_max_age` | **200 000 000** | Keep the default; do **not** raise it to avoid vacuum work |
| `log_autovacuum_min_duration` | **1 s** | Otherwise fleet vacuum behavior is invisible |
| `track_counts` | on | Autovacuum is blind without it |

### 7.3 Transaction-ID wraparound — the DB-per-tenant trap

Each tenant database has its **own** XID space and its own freeze horizon. A tenant that is provisioned and then barely used still accumulates age, and nothing in the request path will ever notice.

**Decided:** a fleet monitor iterates `pg_database` on **every** cluster — not the active-tenant list — every 15 minutes:

```sql
SELECT datname,
       age(datfrozenxid)                              AS xid_age,
       mxid_age(datminmxid)                           AS mxid_age
FROM pg_database
WHERE datallowconn
ORDER BY age(datfrozenxid) DESC;
```

| Threshold | Action |
|---|---|
| `xid_age > 300 M` | Warning; schedule a manual `VACUUM (FREEZE)` for that database in the maintenance window |
| `xid_age > 700 M` | **P1 page.** Run an aggressive freeze now |
| `xid_age > 1.5 B` | Emergency: Postgres will refuse writes at 2 B. Treat as an incident ([20 §4](./20-reliability-dr-and-slos.md)) |
| Any `suspended`/`retired` tenant above warning | Still freeze it — a closed tenant can take the whole **instance** down, because the instance-wide horizon is the oldest database |

A long-running transaction or an abandoned replication slot anywhere on the instance pins the horizon for **all** tenant databases on it. Hence `idle_in_transaction_session_timeout` (§3.2) is mandatory, and orphaned replication slots are alerted on at `pg_replication_slots.wal_status <> 'reserved'`.

### 7.4 Bloat and reindex

| Practice | Rule |
|---|---|
| Measurement | Weekly sampled `pgstattuple_approx` on the high-churn tables of a representative tenant per cluster — not every tenant every night |
| Threshold | Table bloat > 30 % or index bloat > 40 % → schedule maintenance |
| Table repack | `pg_repack` in the maintenance window; `VACUUM FULL` is forbidden on a live tenant (`ACCESS EXCLUSIVE`) |
| Index rebuild | `REINDEX INDEX CONCURRENTLY`, batched by the fleet runner with the same concurrency limits as §5.3 |
| Retention first | Before repacking, confirm retention is actually running. Most protocol-table bloat is a retention job that stopped |
| Partitioned tables | Retention is `DETACH` + `DROP`; bloat is bounded by partition age by construction |
| Statistics | `ANALYZE` after any large backfill; the runner does it as part of the migration step |

---

## 8. Fleet observability

### 8.1 Metrics to expose

| Metric | Type | Labels | Alert |
|---|---|---|---|
| `tenant_engines_resident` | Gauge | `host`, `pod` | > 90 % of `max_engines` sustained 10 min |
| `tenant_engine_cold_starts_total` | Counter | `host` | Cold-start rate > 10 % of tenant-scoped requests |
| `tenant_engine_evictions_total` | Counter | `host`, `reason` (`lru`, `idle`, `invalidated`) | LRU evictions > 1/s = residency cap too low |
| `tenant_engine_create_seconds` | Histogram | `host` | p95 > 150 ms |
| `db_pool_checked_out` | Gauge | `host`, `pool_role` | — |
| `db_pool_saturation` | Gauge | `host`, `pool_role` | checked_out ÷ (pool_size + overflow) summed over engines; > 0.8 for 5 min |
| `db_pool_wait_seconds` | Histogram | `host`, `pool_role` | p99 > 1 s |
| `db_pool_timeouts_total` | Counter | `host` | **any** sustained rate — this is a 503 to a customer |
| `db_connect_failures_total` | Counter | `host`, `cluster_id` | Feeds the per-tenant circuit breaker ([20 §5](./20-reliability-dr-and-slos.md)) |
| `fleet_tenants_total` | Gauge | `status`, `cluster_id` | — |
| `fleet_migration_lag_tenants` | Gauge | `target_version` | > 0 for longer than the planned roll window |
| `fleet_migration_quarantined` | Gauge | — | **> 0 pages** |
| `fleet_migration_duration_seconds` | Histogram | `tier` | p95 regression release over release |
| `fleet_definition_sync_failures_total` | Counter | — | any |
| `pg_database_xid_age` | Gauge | `cluster_id` (**max across databases**, plus a top-5 list in logs) | §7.3 thresholds |
| `pgbouncer_pools_server_active` / `_cl_waiting` | Gauge | `cluster_id`, `pool_mode` | `cl_waiting` > 0 for 1 min |

### 8.2 The cardinality rule

**Decided: `tenant_key` (or tenant id) must never be a Prometheus/OTLP metric label.** At 1 000 tenants, a single histogram with 12 buckets × 5 routes × tenant label is ~60 000 series from one instrument; multiply by hosts and replicas and the metrics backend, not the platform, becomes the outage.

Approved alternatives, in order of preference:

| Need | Mechanism |
|---|---|
| "Which tenant caused this slow request?" | **Exemplars** on the latency histogram carrying `trace_id`; follow the trace, which has `tenant_key` as a span attribute ([20 §3](./20-reliability-dr-and-slos.md)) |
| "Which tenants are noisy right now?" | A scheduled job computes a **top-N (N = 20)** from logs/traces and publishes `tenant_top_consumers{rank="1..20"}` with the tenant key as a *value*, refreshed every 5 minutes. Bounded, stable cardinality |
| "Per-tenant billing/usage" | Aggregated in the warehouse ([18 §6](./18-tenant-placement-residency-and-cost.md)), not in the metrics system |
| "Did tenant X breach its SLO?" | Log-derived or warehouse-derived report, not a live series |
| Legitimate bounded dimensions | `cluster_id`, `region`, `tier`, `host`, `pool_mode`, `status` — all low and fixed cardinality |

`tenant_key` **is** mandatory on every log line and every span ([01 §10](./01-platform-architecture.md)). The rule is about metrics only.

A CI check scans instrument registrations for a tenant-derived label and fails the build.

---

## 9. Admin surface

Fleet screens live in admin-web beside the tenant screens in [16 §8](./16-tenant-lifecycle-and-control-plane.md):

| Screen | Content |
|---|---|
| Fleet migration status | Tenants by `schema_version` and `migration_state`, run progress, quarantined list with last error, retry/quarantine-clear actions |
| Run planner | Target revision, cohort selection, canary set, concurrency and throttle, `--plan` output before execution |
| Connection health | Per-cluster PgBouncer pool saturation, waiting clients, per-host resident engines, cold-start rate |
| Maintenance | XID age per cluster, bloat findings, scheduled reindex/repack jobs |

All gated by `platform.fleet` functionality codes, operator realm only.

---

## 10. Open items

| Item | Recommended default until decided |
|---|---|
| Alembic `downgrade()` bodies | §5.5 — DDL-only downgrades, never wired to the runner |
| Read-replica DSN per tenant | Off. Enable per tenant only when a design note states the acceptable lag ([01 §6](./01-platform-architecture.md)) |
| PgBouncer vs pgcat vs a managed pooler | PgBouncer ≥ 1.24 with prepared-statement tracking (§4.1); revisit if per-pool CPU becomes the bottleneck |
| Sticky routing implementation (ingress hash vs router host) | Ingress consistent hash on the resolved tenant header |
| `max_engines` tuning per tier | Single value per host role; revisit when real residency data exists |

---

## Neighbor

- Platform rules: [01](./01-platform-architecture.md)
- Tenant lifecycle and registry: [16](./16-tenant-lifecycle-and-control-plane.md)
- Clusters and placement: [18](./18-tenant-placement-residency-and-cost.md)
- Backups, PITR, health: [20](./20-reliability-dr-and-slos.md)
- Release and expand/contract wiring: [22](./22-release-and-change-management.md)
