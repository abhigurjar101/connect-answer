# 017 — Single-infrastructure v1 scope

**Status: Decided** (2026-11-17). Amends [016](./016-tenant-placement-and-fleet-scale.md). Binds [06](../PythonPlatform/06-improvements-and-launch-readiness.md), [08 §6](../PythonPlatform/08-hosts-modules-and-runtime.md), [10](../PythonPlatform/10-base-capability-matrix.md), [17](../PythonPlatform/17-tenant-fleet-data-access.md), [18](../PythonPlatform/18-tenant-placement-residency-and-cost.md), [20 §12](../PythonPlatform/20-reliability-dr-and-slos.md), [22 §6](../PythonPlatform/22-release-and-change-management.md).

## Context

[016](./016-tenant-placement-and-fleet-scale.md) sized the platform for 1 000–10 000 tenants across many clusters and two regions. The expected tenant count for the first products is **dozens**. Building multi-cluster placement, worker sharding, sticky routing, and multi-region DR now would spend most of the infrastructure effort on problems that do not exist yet, and delay the product.

Database-per-tenant ([014](./014-python-postgres-backend-of-record.md)) is **unchanged**. Even on one cluster the platform runs N tenant databases, so a small set of tenant-correctness rules must still be built from day one. Retrofitting them onto live tenants is the expensive path.

## Decision

### D1 — v1 supported envelope

| Dimension | v1 value |
|---|---|
| Tenants | **≤ 100** (design for dozens; test at 100) |
| Postgres clusters | **One per region** (primary + in-region standby) |
| Regions | **One** at launch; backups copied to a second region inside the same residency zone |
| PgBouncer | **One transaction-mode listener**; dispatcher, scheduler, and migration runner use a direct DSN |
| Worker topology | One dispatcher process serves every tenant; no slot sharding |

[016](./016-tenant-placement-and-fleet-scale.md) remains the **target architecture** for growth. Its D1 numbers become the envelope only when the triggers in D3 fire.

### D2 — Keep from day one (tenant model and correctness, not scale)

| Keep | Why it cannot wait |
|---|---|
| Database-per-tenant, control-plane registry, lifecycle state machine and per-state HTTP semantics ([16 §1–2](../PythonPlatform/16-tenant-lifecycle-and-control-plane.md)) | This **is** the tenant model; tenant registration and onboarding stay exactly as specified in 16 |
| Provisioner + explicit definition sync (never on host start) | Same operation at 5 or 5 000 tenants |
| Migration runner: sequential loop over tenants, `alembic upgrade head` + definition sync, retry ×3, **quarantine** on failure, one internal canary tenant | N databases need N migrations from the first release; a small amount of code |
| `tenant_cluster` table with **one row** and `tenant_registry.cluster_id` | Free now; makes a second cluster a data change, not a schema migration across every tenant |
| `tenant_work_item` wake-ups in the Platform DB | Workers never poll every tenant database |
| Bounded engine cache (LRU + idle dispose) | An unbounded engine map is a leak at any size |
| Readiness never touches a tenant DB; per-tenant circuit breaker; tenant-scoped 503 | Correctness: one broken tenant must not take down the rest |
| Expand/contract, forward-only migrations, role-level timeouts, XID-age monitor | Cheap now; impossible to retrofit safely |
| `tenant_key` on logs/spans; never a metric label | Changing telemetry shape later breaks dashboards and alerts |

### D3 — Simplified or deferred for v1

| Area | v1 | Deferred until |
|---|---|---|
| Placement scoring, cluster moves, tier density ([18 §3–4](../PythonPlatform/18-tenant-placement-residency-and-cost.md)) | Provisioner assigns the single cluster | Cluster > 60 % full or > 150 tenants |
| Residency reconciler, multi-region ([18 §5](../PythonPlatform/18-tenant-placement-residency-and-cost.md)) | Single region; residency stated on the registry row | First customer outside the home region |
| Cross-tenant analytics pipeline, cost attribution ([18 §6, §8](../PythonPlatform/18-tenant-placement-residency-and-cost.md)) | Not built | First billing or benchmarking need |
| Worker slot sharding, active-tenant prioritization, shedding tiers ([08 §6](../PythonPlatform/08-hosts-modules-and-runtime.md)) | One dispatcher, per-tenant batch cap + round robin only | > 100 tenants, or outbox freshness SLO breached |
| Sticky tenant routing ([17 §2.4](../PythonPlatform/17-tenant-fleet-data-access.md)) | Not built | > 300 tenants per region |
| Session-mode PgBouncer listener ([17 §2.5](../PythonPlatform/17-tenant-fleet-data-access.md)) | Direct DSN for dispatcher/scheduler | Direct connections exceed 20 % of `max_connections` |
| Fleet runner batching, per-cluster concurrency, CPU/lag throttle ([17 §5.3](../PythonPlatform/17-tenant-fleet-data-access.md)) | Sequential loop | Full-fleet migration > 30 min |
| `dedicated` tier, pinned engines, BYOK | Not offered | First contract that requires them |
| Warm-standby DR region ([20 §12](../PythonPlatform/20-reliability-dr-and-slos.md)) | Backup-based recovery from the cross-region copy | First contract with RTO < 4 h |
| Fleet admin screens ([17 §9](../PythonPlatform/17-tenant-fleet-data-access.md)) | Migration status screen only; Grafana for the rest | Second cluster |
| Fleet scale test | **100 synthetic tenants on one cluster** | Re-run at 3× the live tenant count before acting on any trigger above |
| Staging fleet | **10–20 synthetic tenants**, one large | Grows with production |

## Consequences

- Waves A–C deliver a production-ready single cluster sooner. Docs 17 and 18 stay in the repo as the growth design and carry a v1-scope note at the top.
- Every deferred item has a named trigger. Crossing a trigger opens a short design note or ADR before the work starts, not after an incident.
- Because D2 is kept, each deferred item is additive: no tenant data migration, no change to the registry contract, and no change to the tenant onboarding flow.

## Rejected

- **Dropping database-per-tenant for a single shared database.** Rejected again for the reasons in [014](./014-python-postgres-backend-of-record.md) and [016](./016-tenant-placement-and-fleet-scale.md).
- **Dropping the migration runner and `cluster_id` as well.** Both are small today and expensive to retrofit with live tenants.
