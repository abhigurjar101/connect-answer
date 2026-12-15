# 01 — Platform architecture (language-agnostic)

**Status: Decided** for the Python base cutover (2026-11-17).  
**Audience:** Anyone building or reviewing the base platform regardless of runtime language.  
**Implementation binding:** [02-tech-stack-python-postgres-react.md](./02-tech-stack-python-postgres-react.md), [03-repository-structure.md](./03-repository-structure.md).  
**Governing ADR:** application ADR-001/ADR-002 (decision pack v2), sourced from blueprint [014](../Decisions/014-python-postgres-backend-of-record.md). See the ADR numbering crosswalk in the decision pack.  
**Revision:** v2 — 18 November 2026.

This document states **rules**. It does not name framework packages except where a rule is meaningless without a concept name (`ApiResponse`, outbox, Unit of Work).

---

## Reconciliation update — 2026-11-18

This document is the canonical platform policy. The four application surfaces are `marketing-web`, `admin-web`, `main-web`, and `mobile`. The backend remains a Python modular monolith with the deployable host/process boundaries in §3; adding a UI application does not imply adding a backend service or Kubernetes cluster.

Tenancy remains database-per-tenant with a shared control plane for routing metadata. Shared-table/RLS tenancy is not the v1 isolation model. Azure is the approved strategic cloud direction (ADR-004). This platform policy remains provider-portable; Azure resource implementations belong in deployment overlays. Object storage, email and cache are reached only through platform ports (`ObjectStore`, `EmailSender`, cache client); their Azure bindings are ADR-011–013. AWS is a future portability mapping, not a parallel production target. Production deployment must use one selected provider per environment; do not split production dependencies across Render and AWS/Azure.

Messaging is PostgreSQL transactional outbox + PostgreSQL-backed jobs/workflow first. RabbitMQ is optional and is introduced only after a documented need for fan-out, independent consumers, broker-level routing/back-pressure, or operational decoupling. Until then, do not provision a production broker merely because a local Compose service exists.

---

## 1. Purpose and boundaries

### What the platform is

A multi-tenant enterprise **base platform**: identity, authorization, tenancy, persistence patterns, messaging, jobs, workflow, settings/features, audit, storage, integrations, and reusable product modules (Users, Communication, Documents, Reporting, …). Adopting applications add **domain modules**; they do not fork the base.

### What the platform is not

- Not a healthcare/DME domain model (patient, claim, order stay **Application-specific**).
- Not a second UI system (portals live in `ui/` under [UIArchitecture](../UIArchitecture/README.md)).
- Not a dump for secrets or model output. Prompts, OCR text, completions, OTP codes, and tokens stay out of logs, traces, metrics, cache keys, message and job payloads, audit detail, error bodies, and AI requests. Sensitive domain data (including patient identifiers) lives only in the tenant database under [19](./19-data-protection-and-compliance.md).

### Backend of record

**Decided:** one backend runtime family owns business transactions, ownership, authorization, tenant data, and job state. Intelligence/OCR/ML engines may live in specialized packages or worker processes of the **same** platform, called through versioned contracts, returning **metadata only**.

---

## 2. Layering and dependency rules

```text
Hosts                → compose modules + platform
Modules (Service)    → Module Contract, Domain contracts, Repositories façade
Module Contract      → Domain contracts only
Repositories façade  → Domain contracts
Persistence adapters → Domain + Repositories
Infrastructure       → Domain + Persistence (composition root helpers)
Security             → Domain (does not own business modules)
Integrations         → Contract + typed HTTP; provider SDKs stay inside adapters
```

**Decided rules**

1. Hosts do **not** reference persistence adapters or repository implementations directly for business code; they call composition extensions.
2. A module **Service** may reference another module’s **Contract**, never another module’s Service or Persistence.
3. Domain/contracts contain no ORM, bus, scheduler, cloud SDK, or HTTP framework types.
4. Provider SDK types never appear on public contracts or API models.
5. A new business capability is a **module**, not a new host. A new host exists only for a new **deployable process**.

---

## 3. Hosts (deployable processes)

| Host | Responsibility |
|---|---|
| **Api** | HTTP APIs, tenant resolution, authn/authz, OpenAPI |
| **Bff** | Browser cookie session and portal edge. **Required** for web portals |
| **ContinuousWorker** | Outbox dispatch, inbox handlers, long-running process work |
| **Scheduler** | Recurring and one-shot jobs |
| **WorkflowWorker** | Leased workflow instance execution |
| **Intelligence worker** (optional scale-out) | OCR/ML jobs; never called by browsers; reached only over mTLS from workers ([19 §11](./19-data-protection-and-compliance.md)) |

Anonymous / public paths are an explicit allow-list (health, OpenAPI in Development, platform initialize, tenancy provision). Adding a path is a **security change**.

---

## 4. Module shape

Every module has:

| Piece | Holds |
|---|---|
| **Contract** | Interfaces, request/response models, constant codes (auth functionalities, settings, features, jobs, messages, workflows) |
| **Service** | Application services, HTTP controllers/routers, validators, definition sources, handlers |
| **Tests** | Service tests against fakes (no live DB required for unit shape) |
| **Data** (optional) | Module-owned entities + persistence mapping + repository façade extensions |

Registration: one `add_{module}_module()` (name per language) called by each host that runs the module. Api registers HTTP facets; ContinuousWorker registers message handlers; Scheduler registers jobs; WorkflowWorker runs definitions registered in core.

**Sample** (or equivalent) is the only template. Do not invent a second module shape.

---

## 5. Tenancy

### Model

**Decided:** **database-per-tenant**.

- A small **shared control-plane** (tenant registry) holds routing metadata only: key, status, cluster placement, schema version, database reference (never a raw password), verified hosts, and a concurrency token on the registry row.
- Each tenant has its own application database. Placement, residency, and cost live in [18](./18-tenant-placement-residency-and-cost.md). Lifecycle (provision, suspend, retire, offboard) lives in [16](./16-tenant-lifecycle-and-control-plane.md).
- Usernames and emails are unique **within a tenant**, not globally.
- Login requires an explicit tenant key (trusted host mapping or a supplied key). The platform never searches every tenant database by email.

### Resolution

- Api resolves tenant from `X-Tenant-Key` or a **verified** host **before** security runs.
- `TenantContext` and `CurrentUser` are set by the host. Services never read the raw HTTP context for tenant/user.
- Workers restore tenant + correlation from the message/job/workflow envelope. Handlers do not pick a tenant.

### Provisioning

- Publishing tenant schema is an explicit provision or fleet-migration operation, not a side effect of every Api start.
- Definition sync (auth features/functionalities, settings, features, references) runs in that same explicit operation. Host start does **not** write every tenant database. Sync failure fails the operation for that tenant and quarantines it. Fleet rules: [17](./17-tenant-fleet-data-access.md).
- Platform schema (scheduler tables, platform version) publishes through the same contract shape as tenant schema.
- Incompatible platform upgrades are refused by default (no silent allow-incompatible).

### Isolation tests

Every tenant-scoped store needs a test: write under tenant A → read nothing under tenant B. Storage keys are prefixed by tenant key; cross-tenant prefixes are refused before calling the blob provider.

---

## 6. Data access

### Schema ownership

- Tenant and Platform schema are **owned as SQL/DDL** (migrations generate or apply that DDL). The ORM does **not** invent production schema ad hoc.
- Table/column names: **snake_case**.
- Timestamps: timezone-aware UTC (`timestamptz` / equivalent).
- Identifiers: **UUID version 7**, minted by the application before insert when callers need the id.

### Entity contracts (opt-in columns)

| Contract | Purpose |
|---|---|
| Entity id | Stable UUID v7 |
| Concurrency token | Administrative/mutable rows; stale write → **409**, never silent overwrite |
| Created/modified audit | Actor + time when a person authored/edited |
| Created/modified at only | Jobs/state without actor columns |
| Soft delete | Opt-in; `is_deleted`; queries filter; restore must be real |
| Protocol timestamps | Outbox/inbox/idempotency/session/workflow use their own shape |

Soft delete is **not** on every table. Retention purges and security revocations stay **hard** deletes. Natural keys reusable after soft delete use a **partial unique index** excluding deleted rows.

### High-volume append tables

High-volume append tables keep UUID `id` as the API and foreign-key. PostgreSQL does not maintain a clustered index, so locality comes from UUIDv7 plus a BRIN index on `created_at` (or on the id). Monthly range partitions are required on the hottest append tables so retention is `DETACH`, not a mass `DELETE`. A monotonic `seq` is added only where a strict dispatch or change-data cursor needs it. Details: [05](./05-data-model-and-schema.md).

### Repository façade

- Services inject **one** repository wrapper / unit-of-work façade for the request scope.
- Named accessors (e.g. `repos.users`) are extensions beside entities — not a growing god interface.
- Simple write: repository `save()`. Multiple aggregates one commit: **unit of work**.
- Repositories refuse to open without a resolved tenant and refuse reuse after tenant change.
- Connection engines are a bounded cache, not one permanent pool per tenant. Budget, timeouts, and PgBouncer rules: [17](./17-tenant-fleet-data-access.md).
- Read-replica connection is optional and only when a design note says lag is acceptable.
- Raw SQL / procedures go through the relational repository API with bound parameters only — never string-concatenated SQL.
- Provider-specific parameter types stay inside the persistence adapter.

### Concurrency

- Caller passes the expected concurrency token on update.
- Persistence mints a new token on successful save when unchanged by the service.
- Conflict → domain conflict → HTTP **409**.

---

## 7. API conventions

- Routes: `/api/v{version}/...`. Breaking changes add a version; they do not edit an existing one.
- Controllers/routers: authorize, call one service method, return the status from the result type. **No business logic** in the HTTP layer.
- Result type (`ApiResponse`-equivalent): carries the **real** HTTP status (200/400/401/403/404/409/429/500). Services return results for expected failures; they do not throw for those cases.
- Validation runs in the pipeline before the action. Failures are **HTTP 400** with a documented field-error list inside the result envelope. Framework defaults that would emit 422 are normalized to 400. The UI maps 400 field errors, not a second 422 shape.
- Error messages never echo tokens, OTP codes, or patient identifiers.
- OpenAPI is generated from the Api. Interactive API explorer is **Development-only**.

---

## 8. Security

### Authentication

Supported grant patterns (tenant-bound). Default for people is **Authorization Code + PKCE**. The resource-owner password grant is development-only and is not the production path ([015](../Decisions/015-authorization-server-choice.md)).

- Authorization Code + PKCE (web and native)
- Refresh (rotation: new refresh issued; previous rejected)
- Client credentials (service accounts)
- Resource-owner password: Development and bootstrap only, behind an explicit setting, not offered to portals

Signing material comes from configured secret/cert stores. Tokens, refresh tokens, OTP codes, and passwords are never logged, put in audit detail, or returned in error bodies. Sessions store ids, security stamp, and times only.

Account hardening (base Must):

- Failed-attempt lockout
- Session revoke on deactivate / password change
- Inactive user / stamp mismatch rejected on authenticated requests
- MFA (TOTP; WebAuthn/passkeys as Must depth)
- Account lifecycle: forgot/reset/verify/invite with **stateless stamp-bound tokens** or stored **hash of nonce** — never a raw token column

### Authorization (RBAC)

**Decided catalog** (see [09-security-and-rbac.md](./09-security-and-rbac.md)):

| Business term | Table |
|---|---|
| Feature (RBAC area) | `auth_feature` |
| Functionality | `auth_functionality` |
| Role grant | `role_permission` (functionality + access level) |
| User override | `user_permission` (functionality + access level) |

Access levels: **Deny (0)**, **Read (1)**, **Write (2)**. Deny wins. Feature `is_enabled`/`is_active` kill-switches children. Functionality `is_active` fail-closed.

HTTP/function check: permission attribute/dependency on functionality code + required access level.  
**Record check:** after the record is loaded, in the service (ownership/visibility), not in the controller. Missing → NotFound or Forbidden per product rule.

Feature **flags** and **entitlements** are orthogonal; they never replace RBAC.

Modules declare auth features/functionalities in code; provision/host sync writes rows; assignment cannot invent codes.

### Current user snapshot

Cached permission snapshot (functionality → effective access level) invalidates on role, permission, deactivation, and credential changes. Maximum staleness is **30 seconds** across Api replicas (version key or pub/sub). Security-stamp checks use that same cache. Cache unavailable for an authorization decision is **fail closed**. Details: [09](./09-security-and-rbac.md).

---

## 9. Messaging, jobs, workflow

### Outbox

- Publish writes an **outbox row** in the same transaction as the business write when a unit of work is active.
- Payload guard refuses secrets/patient data; send ids and codes, not records.
- Message type names: module-prefixed constants (`sample.note-published`).
- Dispatcher claims due rows for the tenants **assigned to that worker** (batch, claim expiry, per-tenant cap). It does not open every tenant database on a timer. Partitioning and fairness: [08](./08-hosts-modules-and-runtime.md).
- Delivery is **at-least-once**. Handlers must be idempotent. Tenant/correlation already restored.
- After max attempts → dead letter.
- Production refuses in-memory transport.

### Inbox / idempotency

- Inbox dedupes by message id.
- Explicit idempotency keys protect marked HTTP/commands from duplicate effects.

### Jobs

- `JobHandler` + type constants; schedule via scheduler service (once / recurring / unschedule).
- Production refuses in-memory job store.
- Job payloads follow the same do-not-store rule.

### Workflow

- Definition code + version captured on start.
- SQL lease (`lease_owner`, `lease_expires_at`) so one worker owns an instance.
- Resume uses the control-plane due-work list for instances whose lease expired. It does not scan every tenant database on process start.
- Activities must be cancellation-aware and retry-safe.

---

## 10. Cross-cutting platform services

| Capability | Rule |
|---|---|
| Settings | Module-declared definitions; secret values protected; list APIs never return plaintext secrets |
| Features (flags) | Module-declared; fail-closed on cache/DB miss for gates |
| Reference data | Namespaced `type_ref` / `status_ref`; deactivate, don’t delete in-use rows |
| Cache | Tenant key required in every key; no tokens/OTP/PHI; version bump invalidation for config family |
| Audit | Writer uses in-memory values; details = field names / safe codes. Rows are append-only and tamper-evident. See [19](./19-data-protection-and-compliance.md) |
| Storage | Tenant-resolved; type/size allow-list; malware scan before download; key `{tenantKey}/{id}.{ext}`; caller never supplies raw paths |
| Outbound HTTP | Tenant-supplied URLs (webhooks, integrations) go through egress rules that block link-local, metadata, and private ranges after DNS resolution |
| Telemetry | Redaction backstop. Every log and span carries `tenant_key` and `correlation_id`. Tenant id is not a metric label |
| Health | Live vs ready are distinct. Ready checks control plane, Platform DB, and the message broker **only when one is enabled** (none in v1 — ADR-005) — never every tenant database |
| Rate limit | Per-tenant request rate and concurrency are **Must**. 429 includes `Retry-After`. Cluster-wide quota is later |
| Mapping | Explicit mappers; no reflection mega-mapper as default |

### Tenant resource governance

One tenant must not be able to consume the capacity of the cluster. Every limit below is **Must** for launch.

| Limit | Rule |
|---|---|
| Request rate | Per-tenant requests/second at the Api and Bff edge, counted in a shared store so the limit is per tenant, not per pod |
| In-flight concurrency | Per-tenant concurrent-request ceiling; over the ceiling the request is rejected, not queued without bound |
| Database connections | Per-tenant connection cap inside the bounded engine cache; a tenant cannot starve the pool. Budget and PgBouncer rules: [17](./17-tenant-fleet-data-access.md) |
| Worker batch share | Dispatcher and scheduler take a bounded batch per tenant and round-robin across the tenants assigned to the worker ([08](./08-hosts-modules-and-runtime.md)) |
| Storage and job volume | Counted against the matching entitlement row, not enforced only in the UI |

Sourcing and semantics:

- Limit values come from `tenant_entitlement` rows (code → `limit_value`), with a platform default when a tenant has no row. They are configuration, not code constants.
- Exceeding a rate or concurrency limit returns **429** with `Retry-After` in seconds and an `ApiResponse` error code the UI can show. It never returns 500.
- Exceeding a quota entitlement (storage, seats, exports) returns **402** `tenant_quota_exceeded` with the entitlement code — a quota is a business answer, not a throttle, and only a plan change clears it ([16 §2](./16-tenant-lifecycle-and-control-plane.md) is the single statement of status codes per condition).
- Limits apply to API keys and service accounts too; a per-key cap may be stricter than the tenant cap but never looser ([09](./09-security-and-rbac.md)).

---

## 11. Reusable product modules (base kit)

The base ships reusable modules (not domain ERP). Minimum kit for “full-fledged base” (detail in [10-base-capability-matrix.md](./10-base-capability-matrix.md)):

Users/Roles, User profile, Account lifecycle, MFA, Communication (email/SMS), Notifications, Documents (+ ACL/quarantine), Reporting, Approvals, Entitlements, Webhooks, Audit query/retention, Federated search contract, Privacy/DSAR + legal hold, Localization prefs, Integration registry, Sample template module, Intelligence (OCR/classify/barcode/extract) with metadata-only APIs.

Optional later modules (Address, Contact, Organization, …) follow the same module shape when a consumer exists.

---

## 12. Frontend (first-class)

The UI is part of the **base infra**, not an afterthought. Full specification:

| Doc | Content |
|---|---|
| [11-frontend-architecture.md](./11-frontend-architecture.md) | Stack, apps, packages, ownership, done criteria |
| [12-ui-apps-packages-and-patterns.md](./12-ui-apps-packages-and-patterns.md) | Feature manifests, screen patterns, portal inventory |
| [13-ui-contracts-auth-and-data.md](./13-ui-contracts-auth-and-data.md) | Session, API client, cache, realtime, files, jobs |
| [14-design-system-and-quality.md](./14-design-system-and-quality.md) | Tokens, a11y, visual checklist, UI gates |

**Portable rules (summary)**

- Product UI lives under `ui/` as four independently deployable applications: `marketing-web`, `admin-web`, `main-web`, and `mobile` (React Native/Expo) — never inside backend packages.
- Server is authoritative for authorization; UI gates are UX only.
- Permission strings = RBAC functionality codes (+ access level on the client gate).
- API clients generate from OpenAPI; no scattered ad-hoc HTTP.
- EnterpriseDataGrid, forms kit, route manifests, BFF cookie session are base contracts.
- Browsers never call intelligence workers.
- Preserve `/api/v1` or version deliberately when regenerating clients.

---

## 13. Deployment and operations

Full deploy/local-dev specification: [15-deploy-infra-and-local-dev.md](./15-deploy-infra-and-local-dev.md).

- One container image per backend host/process (Api, Bff, ContinuousWorker, Scheduler, WorkflowWorker, optional Intelligence worker); frontend applications are separately built and deployed.
- Local Compose for Postgres, Valkey, object storage, and optional AI profile. RabbitMQ is an optional profile and is enabled only when the broker adoption trigger is met.
- v1 runs **one Postgres cluster per region** for up to 100 tenants ([017](../Decisions/017-single-infrastructure-v1-scope.md)); the multi-cluster fleet design in [17](./17-tenant-fleet-data-access.md)–[18](./18-tenant-placement-residency-and-cost.md) is adopted at its stated triggers.
- Kubernetes/Compose overlays per environment.
- Production guards: refuse in-memory messaging and in-memory schedulers.
- Release gates: backend verify + UI verify + optional E2E smoke + SBOM/audit.
- Backup/restore and key rotation are first-class runbooks (**Application-specific** hosting details).
- Fresh repo bootstrap checklist lives in [15](./15-deploy-infra-and-local-dev.md).

---

## 14. Testing expectations

| Layer | Expectation |
|---|---|
| Domain/service | Fakes for repositories; no live DB required |
| Persistence | In-memory or containerized Postgres suites |
| Architecture | Dependency direction and “no provider types in contracts” enforced by tests |
| Cross-tenant | Explicit isolation tests |
| Contract | OpenAPI/client compatibility gates with `ui/` |
| E2E | Full-stack smoke plus a two-tenant isolation walk |
| Fleet | Provision and migrate a large tenant count; measure connections, migration time, and dispatcher lag ([06](./06-improvements-and-launch-readiness.md)) |

---

## 15. Hard non-negotiables (checklist)

1. Database-per-tenant isolation.  
2. Host sets tenant/user; services do not scrape HTTP.  
3. One repository façade per request scope; UoW for multi-aggregate commits.  
4. Soft delete opt-in; concurrency → 409.  
5. Outbox for reliable side effects; at-least-once; idempotent handlers.  
6. Production refuses in-memory bus/scheduler.  
7. RBAC via `auth_feature` / `auth_functionality` + access levels; record checks after load.  
8. Prompts, OCR text, completions, OTP codes, and tokens never appear in logs, traces, metrics, cache keys, message or job payloads, audit detail, error bodies, or AI requests. Regulated domain data lives in the tenant database under the [19](./19-data-protection-and-compliance.md) classification rules — the rule bounds where data may leak, not what the product may store.  
9. Versioned HTTP API; real status codes on results.  
10. Modules from the Sample shape only.  
11. UI stays in `ui/`; browsers never call intelligence workers directly.  
12. Definition sync is an explicit provision or fleet operation; admins cannot invent executable auth codes.
13. Authorization Code + PKCE is the production login for people.
14. One tenant’s database failure does not mark the Api pod unready.
15. Schema changes follow expand/contract ([22](./22-release-and-change-management.md)).

---

## 16. Open items (explicit)

| Item | Notes |
|---|---|
| SAML / external IdP JIT / SCIM | Application-specific or later Must depth |
| Cluster-wide rate limits | Optional |
| Physical search index | When a consumer requires it |
| Extra access levels beyond Deny/Read/Write | Open in authorization schema |
| Facility/org scope on grants (ABAC-lite) | Open |

---

## Neighbor documents

- Stack: [02](./02-tech-stack-python-postgres-react.md)  
- Tree: [03](./03-repository-structure.md)  
- Schema: [05](./05-data-model-and-schema.md)  
- Hosts: [08](./08-hosts-modules-and-runtime.md)  
- Security: [09](./09-security-and-rbac.md)  
- Must/Should matrix: [10](./10-base-capability-matrix.md)  
- Frontend: [11](./11-frontend-architecture.md)–[14](./14-design-system-and-quality.md)  
- Deploy: [15](./15-deploy-infra-and-local-dev.md)
- Tenant lifecycle: [16](./16-tenant-lifecycle-and-control-plane.md)
- Fleet data access: [17](./17-tenant-fleet-data-access.md)
- Placement: [18](./18-tenant-placement-residency-and-cost.md)
- Data protection: [19](./19-data-protection-and-compliance.md)
- Reliability: [20](./20-reliability-dr-and-slos.md)
- Python runtime: [21](./21-python-runtime-rules.md)
- Releases: [22](./22-release-and-change-management.md)
