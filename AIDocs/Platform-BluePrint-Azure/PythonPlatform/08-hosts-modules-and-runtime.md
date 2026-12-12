# 08 — Hosts, modules, and runtime

**Status: Decided** (2026-11-17). Rules: [01](./01-platform-architecture.md). Tree: [03](./03-repository-structure.md).

---

## 1. Hosts

| Host | Process job | Composes |
|---|---|---|
| `api` | Public/versioned HTTP API | Platform, persistence, security, HTTP pipeline, OpenAPI, module HTTP facets |
| `bff` | Browser cookie session edge | Security session, proxy to Api, CSRF/known-proxy rules |
| `continuous_worker` | Message handlers, OCR orchestration, long work | Persistence, messaging, module handler facets, intelligence client |
| `scheduler` | Recurring/one-shot jobs | Persistence, scheduling, module job facets |
| `workflow_worker` | Leased workflows | Persistence, workflow runtime, module definitions |
| `intelligence` | OCR/ML HTTP worker | Local models; mTLS from workers (API key only as a secondary check, and alone only in local Compose — [19 §11](./19-data-protection-and-compliance.md)); shared storage root |

A feature is not a reason for a new host. Scale by replicating an existing host role.

---

## 2. Composition style

Each host `main` calls ordered setup (names illustrative):

1. `add_platform()` — clock, ids, logging, config  
2. `add_persistence()` — engines, repository wrapper, schema publishers  
3. `add_security()` — Api/Bff only  
4. `add_operations()` — messaging / scheduling / workflow as needed  
5. `add_http_pipeline()` — Api/Bff  
6. `add_{module}()` for each enabled module facet  

Workers receive tenant via `ExecutionScope` when processing envelopes.

---

## 3. Module template

Copy `modules/sample`:

| Package | Contents |
|---|---|
| `*_contract` | Interfaces, DTOs, `AUTH` functionality codes, settings/features/jobs/messages/workflow constants |
| `*_service` | `configure_*`, routers, services, validators, definition sources, handlers, jobs |
| `*_data` (optional) | Entities, SQLAlchemy maps, repo extensions |
| `tests` | Service tests with memory repos |

### Facets

| Facet | Registered on |
|---|---|
| Core services | All hosts that need them |
| HTTP routers | Api (+ Bff only if intentional) |
| Message handlers | ContinuousWorker |
| Jobs / retention | Scheduler |
| Workflow definitions | Core (executed by WorkflowWorker) |

---

## 4. Integration providers

`integrations/{provider}`:

- Contract free of SDK types  
- Service owns typed `httpx` client  
- Retries: safe methods or `Idempotency-Key` only  
- Register with `add_{provider}_module()` on Api and ContinuousWorker as needed  

---

## 5. Runtime paths

### HTTP request (Api)

```text
Tenant resolution → Authn → Authz (functionality + level) → Validation → Service
  → (optional record authz) → Repository/UoW → ApiResponse status
```

### Message

```text
Outbox claim → transport → Inbox dedupe → Handler (tenant restored) → side effects
```

### Job

```text
Scheduler due → JobHandler (tenant from job data) → Save
```

### Workflow

```text
Start/resume → acquire lease → ExecuteAsync activities → release/complete
```

### Intelligence OCR

```text
Documents API → outbox → ContinuousWorker stages file → intelligence HTTP
  → metadata to document_ai_job (no OCR text persisted)
```

---

## 6. Fleet workers

> **v1 ([017](../Decisions/017-single-infrastructure-v1-scope.md)):** **one** dispatcher process serves every tenant — no slots, no partitioning. Built now: `tenant_work_item` wake-ups, the slow safety sweep, per-tenant batch cap, round robin, backpressure, and dead letter. Deferred to the 017 trigger (> 100 tenants or outbox freshness SLO breached): tenant-to-worker partitioning (decided mechanism when it comes: the **control-plane claims table with a lease**), rebalancing, active-tenant prioritization, and tiered shedding.

A worker serves **many tenant databases**. Connection budget and migration fan-out: [17](./17-tenant-fleet-data-access.md). Supported envelope: [ADR 016](../Decisions/016-tenant-placement-and-fleet-scale.md).

### Tenant-to-worker partitioning

| Rule | Detail |
|---|---|
| Assignment | Each worker replica owns a **slot**. A tenant maps to exactly one slot, so two replicas never claim the same tenant's outbox |
| Mechanism | **Decided:** a control-plane claims table with a lease. It handles tenants that differ widely in size, because slots can be rebalanced by hand. (Consistent hashing was rejected for that reason.) |
| Rebalance | Slot count changes drain in-flight claims before the new map takes effect; a claim that expires is reclaimable by the new owner |
| Startup | A worker loads its tenant list from the control plane; it does **not** enumerate databases |

### Waking work

- Default is **event-driven**: a write that creates due work inserts or updates a `tenant_work_item` row in the Platform DB. The worker polls that one table, not N tenant databases.
- A tenant database is opened only when that tenant has due work. Idle tenants cost no connections.
- A slow safety sweep (minutes, not seconds) catches rows a crashed process failed to announce. It is a backstop, never the primary path.
- **Active-tenant prioritization:** tenants with recent due work are polled on the short interval; dormant tenants fall to the long interval and return to the short one on their next event.

### Fairness and backpressure

| Rule | Detail |
|---|---|
| Per-tenant batch cap | One claim cycle takes at most N rows from a tenant, then moves on. A tenant with a backlog cannot monopolize the worker |
| Round robin | The worker cycles its assigned tenants in order; it does not drain tenant A fully before touching tenant B |
| Backpressure | When broker publish latency, DB wait time, or claim-cycle duration exceeds its threshold, the worker reduces batch size and widens the poll interval before it drops anything |
| Shed | Under sustained pressure the worker sheds **lowest-value work first** (retention sweeps, rollups, digest notifications), never outbox dispatch of already-committed business events |
| Dead letter | After max attempts a row moves to `dead_letter` with a replayable admin surface ([10 §1](./10-base-capability-matrix.md)) |

### Envelope

State the supported tenant count per worker replica, the measured claim-cycle time at that count, and the connection budget it implies. The fleet scale test in [06 §3](./06-improvements-and-launch-readiness.md) is what proves the number; it is not a guess written once.

---

## 7. Health and readiness

| Probe | Checks | Failure meaning |
|---|---|---|
| `/health/live` | Process is up and the event loop is responsive | Restart the pod |
| `/health/ready` | **Control plane + Platform DB + broker only** | Stop sending traffic to this pod |
| Startup probe | Same as ready, with a budget (cold start + first config load) | Slow start is not a crash loop |

**One tenant database being unreachable never makes a pod unready.** A failing tenant produces:

- a tenant-scoped **503** (or a queued retry for worker paths) for requests bound to that tenant,
- a **per-tenant circuit breaker** that stops opening connections to that database for a cool-down window and probes with a single request before closing,
- an alert keyed by tenant, and a control-plane status the fleet tooling can read.

Requests for every other tenant keep succeeding on the same pod. A readiness probe that opened every tenant database would take one tenant's outage cluster-wide — that is the failure this rule exists to prevent.

---

## 8. Realtime

Transport: FastAPI WebSockets with a Redis pub/sub backplane ([02 §2.5](./02-tech-stack-python-postgres-react.md)). Realtime is a **signal**, not a data channel — the client re-fetches through the normal API ([13 §4](./13-ui-contracts-auth-and-data.md)).

| Concern | Rule |
|---|---|
| Authentication | The socket authenticates on connect with the same session or token as HTTP. An unauthenticated socket is closed, not downgraded |
| Re-auth | The server tracks token expiry and sends a re-auth challenge before it; a socket that does not re-authenticate in the grace window is closed with a code the client treats as "refresh and reconnect". A long-lived socket never outlives its credential |
| Channels | Channel names are tenant-prefixed (`{tenant_key}:user:{id}`, `{tenant_key}:topic:{code}`). The **server** authorizes each subscribe against the permission snapshot; a client asking for another tenant's channel is refused and the attempt is audited |
| Connection ceiling | Per-pod maximum connections, and a per-tenant share of it. Over the ceiling the server refuses the upgrade with a status that tells the client to poll |
| Routing | Sticky routing (session affinity) so a reconnect lands on a pod that already holds the subscription state, with the backplane covering the cross-pod case |
| Reconnect | Exponential backoff **with jitter**. A pod restart must not produce a synchronized reconnect storm |
| Deliberate shed | Realtime is sheddable. When the backplane is down or the ceiling is reached, the platform falls back to polling and says so; poll fallback is required whenever realtime ships |

---

## 9. Workflow design (platform-owned runtime)

[02 §2.4](./02-tech-stack-python-postgres-react.md) keeps a platform-owned SQL-leased runtime for short flows and routes multi-day orchestration to Temporal, which is adopted only when the first such flow is designed. These rules govern the platform-owned runtime.

| Concern | Rule |
|---|---|
| Definition versioning | `definition_code` + `version` is captured on start and never changes for that instance |
| In-flight policy | A new version does **not** migrate running instances. Old versions stay registered until their instances finish or are cancelled; a deploy that drops a version with live instances is refused |
| Compensation | A flow that mutates across aggregates declares compensating activities in reverse order. Activities are idempotent and cancellation-aware; compensation runs on failure or explicit cancel |
| Durable timers | A wait writes `wake_at` on `workflow_instance` and a `tenant_work_item`. Timers survive process restart and deploy because nothing lives in process memory |
| Poison instances | After max attempts an instance moves to a terminal `poison` state with the last error summary. It stops consuming leases and appears in the operator view; it is never retried silently forever |
| Stuck leases | An operator view lists instances whose `lease_expires_at` has passed, grouped by tenant and definition, with actions to force-release, retry, or cancel. Every action is audited |

---

## 10. Sample obligations

Sample must demonstrate:

- Versioned authenticated list/detail/create  
- Functionality permission + record check  
- Outbox publish  
- One recurring job  
- One workflow definition  
- Optional report/search provider seam  

It is the only template for `new-module`.

---

## 11. Configuration sections (logical)

| Section | Used by |
|---|---|
| `Database` / tenant registry | All persistence hosts |
| `Security` | Api, Bff |
| `Messaging` | Api (publish), ContinuousWorker |
| `Scheduling` | Scheduler |
| `Storage` | Api, ContinuousWorker, intelligence |
| `Cache` | Api, workers as needed |
| `Telemetry` | All |
| `Intelligence` | ContinuousWorker client + intelligence host |

Production overlays must set durable messaging and scheduling.

---

## Neighbor

- Launch waves: [06](./06-improvements-and-launch-readiness.md)  
- Security: [09](./09-security-and-rbac.md)  
- Fleet data access: [17](./17-tenant-fleet-data-access.md)  
- Reliability and SLOs: [20](./20-reliability-dr-and-slos.md)
