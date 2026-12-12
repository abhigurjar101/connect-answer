# 02 — Tech stack (Python + PostgreSQL + React)

**Status: Decided** for the Python base blueprint (2026-11-17; v2 Azure bindings 2026-11-18). Portable rules: [01-platform-architecture.md](./01-platform-architecture.md). ADR: [014](../Decisions/014-python-postgres-backend-of-record.md).

This document chooses **implementation technology**. It does not weaken the language-agnostic rules in 01.

---

## 1. Summary

| Layer | Choice |
|---|---|
| Backend language | Python **3.14** (3.13–3.14 supported; adopt 3.15 at 3.15.1+ once OCR/ML wheels are verified) |
| API framework | FastAPI + Uvicorn |
| Database | PostgreSQL **18** (adopt 19 at 19.1+) |
| Tenancy storage | Database-per-tenant + Platform DB; one cluster per region in v1 ([017](../Decisions/017-single-infrastructure-v1-scope.md)) |
| ORM / SQL | SQLAlchemy 2.0 (async) + Alembic |
| Frontend | Existing `ui/` — React 19 + Vite + Expo (unchanged) |
| Package/workspace | `uv` + `pyproject.toml` workspaces |
| Messaging | PostgreSQL transactional outbox + PostgreSQL-backed jobs first; RabbitMQ 4.x optional via `aio-pika` when adoption criteria are met |
| Cache | Valkey/Redis-protocol cache + process L1 (Valkey locally/CI; Azure Managed Redis in production — ADR-013) |
| Jobs / scheduling | **Decided:** platform-owned Postgres job store; Taskiq executes only; Production forbids in-memory (rationale in §2.4) |
| Workflow | **Decided:** build the SQL-leased short-flow runtime; Temporal **deferred** until a real multi-day flow exists (§2.4) |
| Authn | Authorization server per [015](../Decisions/015-authorization-server-choice.md); PKCE for people |
| Tests | pytest + pytest-asyncio + import-linter |
| Telemetry | OpenTelemetry Python → OTLP |
| Intelligence | In-platform FastAPI worker packages (RapidOCR, PyMuPDF, FastEmbed, …); vectors in **pgvector** |
| Infra delivery | OpenTofu/Terraform (IaC) + Argo CD or Flux (GitOps) + Kyverno admission policies (§5) |

---

## 2. Backend stack (detail)

### 2.1 HTTP and application

| Concern | Choice | Notes |
|---|---|---|
| API | FastAPI | OpenAPI from types; async-first |
| ASGI server | Uvicorn (under Gunicorn with `uvicorn_worker.UvicornWorker` on `api`/`bff` — [21 §6](./21-python-runtime-rules.md)) | One process model per host image |
| Settings | pydantic-settings | 12-factor config |
| Validation | Pydantic v2 | Request/response models |
| DI | FastAPI Depends + composition modules | Mirror host “AddX” extensions |
| Result envelope | Shared `ApiResponse` Pydantic model | Real HTTP status |
| Validation errors | `RequestValidationError` handler registered on every host app | **Required.** Rewrites Pydantic's default 422 into `ApiResponse` with HTTP **400** and a field-error list (`{ "field": "<dotted path>", "code": "<rule>", "message": "<safe text>" }`). A raw 422 escaping to a client is a bug ([01 §7](./01-platform-architecture.md), [13 §2](./13-ui-contracts-auth-and-data.md)) |
| API versioning | Path `/api/v1` | Breaking → `/api/v2` |
| Docs UI | Scalar or Swagger | Development only |

### 2.2 Data

| Concern | Choice | Notes |
|---|---|---|
| RDBMS | PostgreSQL 18 | UUID, JSONB, partial indexes, native `uuidv7()` (app still mints ids), async I/O. RLS available but **not** the v1 tenancy model |
| Driver | asyncpg | SQLAlchemy async engine. Behind PgBouncer ≥ 1.24 transaction pooling with `max_prepared_statements` > 0, asyncpg's statement cache stays **on** ([17 §4.1](./17-tenant-fleet-data-access.md)) |
| Vectors | pgvector | Embeddings from the intelligence worker live in the tenant database, never in a shared index |
| ORM | SQLAlchemy 2.0 | Explicit mappings; no inherited base table for every entity |
| Migrations | Alembic | Tenant and Platform revision lines. Fleet fan-out is [17](./17-tenant-fleet-data-access.md), not “run on Api start” |
| Pooling | PgBouncer ≥ 1.24 (transaction, `max_prepared_statements` > 0) for Api request paths. On Azure use the Flexible Server built-in PgBouncer (1.25.x, port 6432) and set `pgbouncer.max_prepared_statements` explicitly — its documented default is 0 | Dispatcher, scheduler, and migrations use a **direct DSN** in v1 (session-mode listener at growth — [017](../Decisions/017-single-infrastructure-v1-scope.md)). Transaction pooling forbids `LISTEN/NOTIFY`, session advisory locks, and session `SET` |
| IDs | uuid-utils / uuid6 for UUIDv7 | Minted in app (`IdGenerator`) |
| Password hashing | argon2-cffi | |
| Encryption | cryptography + KMS envelope | Settings secrets plus field-level keys in [19](./19-data-protection-and-compliance.md) |

### 2.3 Security

| Concern | Choice | Notes |
|---|---|---|
| OIDC/OAuth2 | Dedicated authorization server first; Authlib only if ADR [015](../Decisions/015-authorization-server-choice.md) keeps it | Production people-login is Authorization Code + PKCE. Password grant is Development only. Step-up is `acr_values` on the auth-code flow — no bespoke MFA grant |
| HTTP auth | JWT bearer validation middleware | Current user + permission snapshot |
| RBAC | `auth_feature` / `auth_functionality` grants | [09](./09-security-and-rbac.md) |
| MFA TOTP | pyotp | |
| WebAuthn | webauthn (Python) | |
| BFF cookies | Separate Bff host | Same rules as decision 006 |

### 2.4 Messaging, jobs, workflow

| Concern | Choice | Notes |
|---|---|---|
| Outbox/inbox | SQL tables + dispatcher | Same semantics as 01 |
| Broker | **Optional:** RabbitMQ 4.x (quorum queues) | Do not deploy in v1 by default. Begin with transactional outbox + PostgreSQL-backed work dispatch. Add RabbitMQ only when fan-out, independent consumers, broker routing/back-pressure, or operational decoupling justify it; retain outbox/inbox and idempotency semantics. |
| In-memory bus | Dev only | Production guard refuses |
| Job execution | Taskiq workers | Typed async handlers. CPU-bound work leaves the event loop ([21](./21-python-runtime-rules.md)) |
| Schedules | **Platform-owned Postgres job store** | One-shot and recurring rows in the Platform DB. Taskiq only executes. Production refuses an in-memory store |
| Workflow | Platform-owned SQL lease for short flows | Long-running orchestration goes to **Temporal**, adopted only when the first multi-day flow is designed. Do not grow the in-house engine toward those cases |

#### Scheduler — Decided

**Decided: the scheduler is platform-owned on PostgreSQL**, like the workflow runtime. Taskiq executes work; it does not own schedules. This is the initial durable-work strategy and does not require RabbitMQ.

Judged against the [01 §9](./01-platform-architecture.md) contract — durable store, schedule-once, schedule-recurring, unschedule, misfire policy, Production refuses in-memory — no candidate library clears it whole. APScheduler's job stores are durable but misfire handling is per-job configuration rather than a platform policy, and it has no multi-tenant notion. Celery Beat's schedule is a single process's state and is not transactionally tied to a business write. Taskiq's scheduler sources from a schedule source with no durable unschedule or misfire contract. Each would need a Postgres table behind it anyway, so the table is the product and the library is not — owning `job_definition` / `job_trigger` / `job_fire` / `job_tenant_binding` ([05 §11](./05-data-model-and-schema.md), [05a §2](./05a-module-table-contracts.md)) gives one durable store, one misfire policy, and one Production guard, and it reuses the leasing the workflow runtime already needs.

#### Workflow — Decided (build, with a named boundary)

**Decided: build the short-flow runtime; adopt Temporal at the boundary.** The platform already owns leases, outbox, and a durable job store, so an approval or document flow that completes in minutes is a thin layer over infrastructure that must exist regardless — adding Temporal for those would mean a second worker fleet, a second operational model, and a second place to look when something is stuck.

**Temporal is not deployed in v1.** It is a second worker fleet and operational model, so it arrives with the first flow that actually needs it, not before. Until then the platform has the outbox, Taskiq execution, PostgreSQL job store, `tenant_work_item`, and the lease runtime; that is enough moving parts for v1. RabbitMQ remains optional and is not counted as a required v1 mechanism.

The boundary is explicit: a flow that must **survive deploys for days**, fan out widely, or carry complex compensation across services goes to Temporal rather than growing the in-house engine toward it. The platform-owned runtime is deliberately small and its obligations — definition versioning, in-flight policy, compensation, durable timers, poison instances, and an operator view for stuck leases — are specified in [08 §9](./08-hosts-modules-and-runtime.md). If those obligations start to grow, that is the signal to move the flow to Temporal, not to extend the engine.

### 2.5 Cache, storage, HTTP, realtime

| Concern | Choice |
|---|---|
| Cache | `redis.asyncio` (wire-compatible with Valkey and Azure Managed Redis) + optional cashews; tenant-prefixed keys. Production: Azure Managed Redis (ADR-013); core commands only, no Redis Enterprise modules |
| Object storage | `ObjectStore` port. Adapters: local filesystem (dev); **Azure Blob** via `azure-storage-blob` async client with workload identity (production — ADR-011); S3-compatible (aioboto3) kept for MinIO local runs and the AWS portability mapping |
| Outbound HTTP | httpx + tenacity; retries for safe methods or `Idempotency-Key`. Tenant URLs pass the egress guard in [01](./01-platform-architecture.md) |
| Malware scan | **ClamAV** (`clamd`) as a sidecar or shared service, behind a `MalwareScanner` contract so a managed scanner can replace it without touching the Documents module | Scan runs out of band after upload; quarantine blocks download until the state is clean. State machine: [10 §4](./10-base-capability-matrix.md) |
| Realtime | FastAPI WebSockets + Redis pub/sub | Channel names include tenant key; poll fallback remains. Scale rules in [08](./08-hosts-modules-and-runtime.md) |
| Email | `EmailSender` port. `EmailService` resolves the provider per tenant: Microsoft Graph first, Google / plain SMTP later (ADR-012); aiosmtplib + Mailpit locally | Per-tenant SPF/DKIM/DMARC is a Communication requirement |
| SMS | Twilio REST inside the Integration adapter |

### 2.6 Observability and quality

| Concern | Choice |
|---|---|
| Logging | structlog |
| Tracing/metrics | OpenTelemetry SDK |
| Health | `/health/live`, `/health/ready` |
| Unit/integration tests | pytest, pytest-asyncio, pytest-cov |
| Architecture tests | import-linter (or custom AST tests) |
| HTTP contract tests | schemathesis or openapi-driven checks |
| Lint/format | ruff + mypy over the **whole** `backend` tree, with per-package strictness ratchets; `strict = true` on `domain`, `repositories`, and every `*_contract` package ([06 §5](./06-improvements-and-launch-readiness.md)) |

### 2.7 Intelligence (PIP)

| Concern | Choice |
|---|---|
| Hosting | `workers/intelligence` (or retained `workers/ai-python`) as deployable |
| Framework | FastAPI |
| OCR | RapidOCR + PyMuPDF; evaluate **Docling** / vision-language-model OCR for layout-heavy documents |
| Embeddings | FastEmbed → stored in **pgvector** in the tenant DB |
| LLM access | **Open:** an internal LLM gateway (model routing, redaction, never-store rules from [19 §2](./19-data-protection-and-compliance.md)) before any module calls a hosted model |
| Contract | Metadata-only responses; shared storage keys; **mTLS** between platform workers, API key only as a secondary check ([19 §11](./19-data-protection-and-compliance.md)) |

Browsers never call the intelligence worker.

---

## 3. Frontend stack

**Decided** — full UI blueprint: [11](./11-frontend-architecture.md)–[14](./14-design-system-and-quality.md).  
Historical detail may also be read from [UIArchitecture/01-frontend-stack.md](../UIArchitecture/01-frontend-stack.md).

| Concern | Choice |
|---|---|
| Web | React 19.2 + TypeScript strict + Vite 8 + React Compiler |
| CSS | Tailwind 4 + source-owned `ui-web` (Base UI under facades) |
| Data | TanStack Query |
| Forms | React Hook Form + Zod |
| Grid | EnterpriseDataGrid (TanStack Table + Virtual) |
| Charts | Apache ECharts |
| Mobile | Expo **SDK 56** (New Architecture only) + Expo Router; DPoP-bound tokens ([015](../Decisions/015-authorization-server-choice.md)) |
| API types | Orval (or equivalent) from **FastAPI OpenAPI** |
| Auth UX | BFF cookie session for web; SecureStore on mobile |
| Verify | `tools/verify-ui` |

Fresh repo: scaffold `ui/` from docs **11–14**, not from a .NET assumption. Cutover: point OpenAPI codegen at the Python Api; keep routes/permissions stable or version.

---

## 4. Data platform

| Item | Decision |
|---|---|
| Engine | PostgreSQL 18 |
| Isolation | One database per tenant |
| Control plane | Shared registry DB or schema (routing metadata only) |
| Platform DB | Scheduler/Quartz-equivalent tables, platform schema version |
| Migrations | Alembic Tenant + Platform; apply on provision/upgrade |
| Replica | Optional read DSN per tenant (**Application-specific** usage) |

---

## 5. Deploy tooling

| Concern | Choice |
|---|---|
| Containers | One Dockerfile per host |
| Local | Docker Compose (Postgres, Valkey, MinIO optional, intelligence profile; RabbitMQ optional profile only) |
| K8s | Kustomize base + overlays |
| IaC | **OpenTofu / Terraform** for clusters, databases, buckets, KMS, DNS |
| GitOps | **Argo CD or Flux** reconciles `deploy/` overlays; drift is reverted by the controller, not by a custom job ([22 §6](./22-release-and-change-management.md)) |
| Admission policy | **Kyverno** (or equivalent) verifies cosign signatures and SLSA provenance ([22 §7](./22-release-and-change-management.md)) |
| One-click | Port `tools/deploy.ps1` / OneClickDeploy profiles to Python images (local and demo environments) |
| Secrets | Azure Key Vault via AKS workload identity (Secrets Store CSI driver); env only for local |

---

## 6. Explicit non-goals for v1 stack

- Django as the primary API framework (patterns differ from modular FastAPI hosts).
- Mongo as primary SoR (optional adapter only if a design requires it).
- GraphQL as primary public API.
- Next.js rewrite of portals.
- Shared-table tenancy with RLS as the isolation model.

---

## 7. Python-native advantages to use (not available / weak on .NET path)

These are **allowed strengths** of the Python base — use them behind module/worker boundaries without violating 01:

1. **OCR / document intelligence** — RapidOCR, PyMuPDF, layout/checkbox tooling already proven in-repo.
2. **Embeddings / local RAG helpers** — FastEmbed and similar.
3. **Data science / analytics helpers** — pandas/polars for report jobs, always off the Api event loop ([21](./21-python-runtime-rules.md)).
4. **Scientific validation** — richer parsing for barcodes, PDFs, images in one worker.
5. **ML experimentation lab** — isolated ai-lab routes returning metrics metadata only.
6. **Typing + OpenAPI** — Pydantic models as single source for validation and docs.
7. **uv workspaces** — fast, lockfile-friendly monorepo packaging.

Business transactions, RBAC, and tenant SoR still follow 01 — libraries do not become a second architecture.

---

## 8. Async rules (short)

Api and request-path workers stay async. Do not call `requests`, `time.sleep`, or synchronous database drivers on that loop. Report export, PDF, and OCR run in a process pool or the intelligence/scheduler worker. Full rules: [21](./21-python-runtime-rules.md).

## Neighbor

- Structure: [03](./03-repository-structure.md)
- Security: [09](./09-security-and-rbac.md)
- Fleet: [17](./17-tenant-fleet-data-access.md)
- Runtime: [21](./21-python-runtime-rules.md)
- Launch: [06](./06-improvements-and-launch-readiness.md)


## Cloud provider binding — Azure strategic cloud (ADR-004)

The platform technology choices above remain provider-portable. Azure is the approved strategic cloud. The existing .NET/MySQL application remains in operation; the new Python platform is added using a hybrid reuse strategy for suitable Azure foundations and isolated application/data resources:
- Keep infrastructure modules provider-adapter based; use Azure deployment overlays as the active target and do not make Render a production dependency.
- Do not create a parallel AWS production deployment under this ADR.
- Keep PostgreSQL 18, database-per-tenant, PgBouncer transaction pooling, a Redis-protocol cache, the `ObjectStore` and `EmailSender` ports, Kubernetes, OpenTofu/Terraform, GitOps, and OpenTelemetry as the portable contracts. "S3-compatible" is no longer the storage contract — the port is.
- Azure bindings: Flexible Server 18 + built-in PgBouncer; Azure Blob adapter (ADR-011); per-tenant email integrations (ADR-012); Azure Managed Redis (ADR-013); Key Vault + workload identity; Azure Monitor via the OTel collector.
- Cloud-specific resource names, networking, KMS/Key Vault, managed PostgreSQL, cache, ingress/WAF, and monitoring implementations belong in provider overlays.

