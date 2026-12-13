# Reconciliation status — 2026-11-18

> **Authoritative update:** This document is now bound to the approved canonical platform decisions in §5. Where any older tree comments or proposal language below conflict with §5 or §6, §5/§6 prevail. Do not implement the old Render + AWS split, shared database/RLS tenancy, three-host model, or one-web-app model. Azure strategic cloud is approved under ADR-004; exact resource topology and cost validation remain implementation gates. **v2 (2026-11-18):** frontend root is `ui/` (01 is canonical), Kubernetes manifests live only in `deploy/`, one Dockerfile per host, Azure storage/email adapters.

# Proposed structure (refined) — connect-answer-ai

**Status: Proposed** (2026-11-18). Not built. To be implemented as a **fresh repository** outside CA-Admin.
**Application:** connect-answer-ai, the AI Employees product (Sales, Service, Billing, Intake employees for small businesses, with a healthcare/DME mode). It is the **first application** of the NextGen platform blueprint; for now only its own repository is built.
**Inputs:** the refined structure proposal (Downloads/Proposed-Structure-refined.txt) and this blueprint (`AIDocs/PythonPlatform/`, ADRs 014–017).

This document fixes the starting repository layout, says what each folder owns, lists the blueprint rules that carry over, and names the decisions that must become ADRs **before** coding starts. Where it diverges from the NextGen blueprint, it says so explicitly.

---

## 1. Principles

1. **Use the canonical platform baseline:** Python modular monolith, the canonical Api/Bff/worker/scheduler/workflow/intelligence host boundaries, PostgreSQL database-per-tenant, Kubernetes, and four frontend applications. Azure is the approved strategic cloud direction under ADR-004; use Azure provider overlays.
2. **Keep the blueprint's protective rules:** auth depth, permission model, outbox semantics, data classification and encryption, tamper-evident audit, expand/contract migrations, async runtime rules, SLOs and restore drills.
3. **Every divergence from the NextGen blueprint is an ADR** in this repository, not a silent change.
4. **Only `tenants` exists in the skeleton.** Other modules are created when their coding starts, from the same module template.

---

## 2. Repository tree

Legend: `★` = added from the NextGen blueprint during refinement. Everything else is from the refined proposal.

```text
connect-answer-ai/
├── AGENTS.md                       # root agent instructions → .ai/ and AIDocs/11-Agent
├── CLAUDE.md                       # one line: @AGENTS.md
├── README.md
├── CONTRIBUTING.md
├── .gitignore  .editorconfig  .pre-commit-config.yaml  .gitleaks.toml
├── .env.example                    # CONNECT_* variables, no values
├── Makefile                        # bootstrap | dev | test | lint | migrate | export-openapi | gen-client
├── docker-compose.yml              # postgres (+pgvector), valkey, mailpit, minio; profiles: intelligence, clamav, rabbitmq (optional)
├── deploy/                         # ONLY home for Kubernetes: Kustomize base + overlays (dev/stage/prod), config/base; reconciled by Argo CD/Flux
├── azure-pipelines.yml             # entry pipeline; extends .azuredevops/pipelines/*
├── pyproject.toml                  # uv workspace, Ruff (incl. ASYNC + banned-api ★), type checker, pytest
├── uv.lock
├── package.json                    # pnpm workspace root
├── pnpm-workspace.yaml
│
├── backend/
│   ├── pyproject.toml
│   ├── alembic.ini                 # three named sections — control_plane | platform | tenant — each script_location = ../database/<db>/migrations
│   ├── src/connect/
│   │   ├── hosts/
│   │   │   ├── api/                # FastAPI + Uvicorn
│   │   │   ├── bff/                # browser cookie-session and portal edge
│   │   │   ├── continuous_worker/  # outbox dispatch, inbox handlers, process work
│   │   │   ├── scheduler/          # durable recurring/one-shot jobs
│   │   │   ├── workflow_worker/    # SQL-leased workflow execution
│   │   │   └── intelligence/       # optional OCR/ML scale-out worker
│   │   │
│   │   ├── platform/
│   │   │   ├── common/             # errors, ids (UUIDv7), pagination (keyset), time, ApiResponse ★
│   │   │   ├── config/             # Settings from CONNECT_* env; production refuses unsafe settings ★
│   │   │   ├── auth/               # Ory Hydra integration, platform login, tenant-bound principal, local dev bypass (dev only)
│   │   │   ├── security/           # permission catalog, Deny/Read/Write levels, snapshot, record checks ★
│   │   │   ├── tenancy/            # server-side tenant resolution, tenant-scoped sessions (see ADR-002)
│   │   │   ├── messaging/          # event contracts, transactional outbox, inbox, dedupe, dead letter ★
│   │   │   ├── jobs/          ★    # job definitions, triggers, leases, misfire policy (Postgres-backed)
│   │   │   ├── audit/         ★    # append-only, hash-chained audit writer
│   │   │   ├── crypto/        ★    # KMS envelope encryption, per-tenant key, field encryption, blind index
│   │   │   ├── http/          ★    # SafeAsyncTransport egress guard (SSRF), outbound client factory
│   │   │   ├── observability/      # structured logging + PHI redaction, OpenTelemetry; approved error tracker adapter if used
│   │   │   └── persistence/        # engine, session helpers, tenant-scoped repositories, UoW, concurrency token ★
│   │   │
│   │   ├── modules/
│   │   │   ├── README.md           # module layout and rules
│   │   │   └── tenants/            # tenant registry, memberships, industry flag (healthcare on/off)
│   │   │       # planned (created when coding starts):
│   │   │       #   brain/      company profile, knowledge, facts per tenant
│   │   │       #   employees/  hired AI employees, duties catalog, duty states
│   │   │       #   contacts/   customers/patients, consent, do-not-contact, contact limits
│   │   │       #   calls/      Service employee: inbound/outbound calls, transcripts, outcomes
│   │   │       #   outreach/   Sales employee: leads, email/text/chat plays
│   │   │       #   billing/    payment reminders, coverage checks, claims, prior auth
│   │   │       #   intake/     documents, referrals, paperwork checks
│   │   │       #   workqueue/  "Needs you" tasks, handoffs between employees, approvals
│   │   │       #   workflows/  client-built workflows from proven blocks
│   │   │       #   plans/      subscriptions, usage counting (metering ★), FluidPay
│   │   │       # each module:
│   │   │       #   contract.py      ★ public surface: DTOs, events, permission codes other modules may import
│   │   │       #   domain/          entities, value objects, rules (no framework imports)
│   │   │       #   application/     commands, queries, use cases
│   │   │       #   infrastructure/  repositories, external adapters
│   │   │       #   api/             routes and schemas
│   │   │       #   tests/
│   │   │
│   │   ├── integrations/           # adapters only; modules depend on ports, not vendors
│   │   │   ├── ports.py            # ObjectStore, EmailSender, Telephony, Payments, LlmProvider ★ protocols
│   │   │   ├── telephony/          # twilio/, vapi/
│   │   │   ├── email/              # resolved per tenant by EmailService (ADR-012): msgraph/ first; google/, smtp/ as phases need
│   │   │   ├── storage/            # azure_blob/ (production, ADR-011), s3/ (MinIO local + AWS portability), local_fs/
│   │   │   ├── llm/           ★    # model provider adapters, called only through ai/gateway
│   │   │   ├── payments/           # fluidpay/ (later)
│   │   │   └── external_services/  # clearinghouse, EHR, fax-to-email (later)
│   │   │
│   │   └── ai/                     # product-facing AI runtime, separate from developer agents
│   │       ├── gateway/       ★    # single door to models: allow-list, redaction, metering, kill switch
│   │       ├── agents/             # employee runtimes (Sales, Service, Billing, Intake)
│   │       ├── tools/              # allowlisted, least-privilege tool registry (tool ∩ user permissions ★)
│   │       ├── prompts/            # versioned prompt files per employee and duty
│   │       ├── retrieval/          # pgvector + full-text search over the Brain, tenant-filtered, with citations
│   │       └── evaluations/        # golden conversations, groundedness, safety, cost
│   │
│   └── tests/
│       ├── conftest.py             # Testcontainers PostgreSQL, migrated once per run
│       ├── unit/
│       ├── integration/
│       ├── architecture/           # import-linter: module boundaries, layering, banned imports ★
│       ├── contract/               # OpenAPI drift and event schema tests
│       ├── migration/              # per DB line (control_plane, platform, tenant): upgrade from scratch and from previous release; banned ops ★
│       ├── isolation/              # cross-tenant access denied; unscoped writes rejected
│       └── security/          ★    # authz deny-wins, redaction, SSRF, PHI never in logs
│
├── database/                       # three databases, three independent Alembic lines; no RLS tenancy policies
│   ├── control_plane/              # ONE shared DB: tenant registry, routing, placement, schema version, verified hosts, DB references (no raw passwords)
│   │   ├── migrations/             # Alembic env + versions/ (alembic -n control_plane); applied first on every release
│   │   ├── schema/                 # erd.dbml, data-dictionary.md
│   │   └── seed_data/              # synthetic registry rows for local/dev only
│   ├── platform/                   # ONE shared DB: job store, workflow leases, tenant_work_item, platform version (no tenant business data)
│   │   ├── migrations/             # Alembic env + versions/ (alembic -n platform)
│   │   ├── schema/                 # erd.dbml, data-dictionary.md
│   │   └── seed_data/              # job/definition fixtures for local/dev only
│   ├── tenant/                     # ONE DB PER TENANT: module tables, outbox/inbox, audit chain, pgvector embeddings
│   │   ├── migrations/             # Alembic env + versions/ (alembic -n tenant); fanned out by provision/fleet-migrate, never on Api start
│   │   ├── schema/                 # erd.dbml, data-dictionary.md, classification.md ★ (PHI column register)
│   │   └── seed_data/              # synthetic tenant data only; no production or patient data
│   ├── conventions/                # naming-conventions.md, expand-contract.md, banned-operations.md (shared by all three)
│   ├── security/                   # database roles per DB, PHI field register, audit grants, cross-DB grant boundaries ★
│   ├── scripts/                    # backup.sh, restore-drill.sh, anonymize.sql, fleet-migrate.sh (order: control_plane → platform → tenant)
│   └── README.md                   # which DB owns what; migration order; how to add a revision to each line
│
├── ui/                             # canonical frontend root (01 §12)
│   ├── apps/                       # four independently deployable apps (ADR-008); none implies its own backend service
│   │   ├── marketing-web/          # 1. Marketing — public site: product, pricing, lead capture
│   │   │   ├── src/                # pages, content, lead-capture forms → public Api allow-list only
│   │   │   └── README.md           # no tenant session, no authenticated data; strict CSP + CDN caching
│   │   ├── admin-web/              # 2. Admin — super-admin and tenant-admin portal
│   │   │   ├── src/                # route manifest, features: tenants, users/roles, RBAC matrix, settings, audit, dead-letter replay
│   │   │   └── README.md           # BFF cookie session; staff sign-in federated to Entra; admin authorization boundary
│   │   ├── main-web/               # 3. Main — authenticated tenant application
│   │   │   ├── src/                # route manifest, features per product module (brain, employees, workqueue, …)
│   │   │   └── README.md           # BFF cookie session; tenant-bound identity; main authorization boundary
│   │   └── mobile/                 # 4. Mobile — React Native + Expo (Expo Router)
│   │       ├── app/                # screens/routes; shares contracts, Zod schemas, permission codes; no DOM/Tailwind
│   │       └── README.md           # SecureStore + DPoP-bound tokens; built and released via Expo EAS, not a container
│   ├── packages/                   # shared design system, auth, API clients, permissions, utilities
│   │   ├── shared-ui/              # design tokens, components, Storybook
│   │   ├── shared-types/
│   │   ├── api-client/             # generated from contracts/openapi.json
│   │   ├── permissions/       ★    # generated from x-required-permission in the OpenAPI
│   │   ├── authentication/         # OIDC/BFF browser and native mobile auth helpers
│   │   ├── utilities/
│   │   └── config/                 # eslint, prettier, tsconfig, vitest bases
│   └── tests/
│       ├── unit/
│       └── e2e/                    # Playwright per web app: marketing-web, admin-web, main-web (incl. two-tenant isolation walk ★); mobile e2e via Maestro/Detox
│                                   # shared packages are imported by each app; app shells deploy independently
│
├── contracts/
│   ├── openapi.json                # exported from FastAPI; CI fails on drift
│   └── events/                ★    # versioned event schemas (JSON Schema)
│
├── AIDocs/
│   ├── 00-Product/                 # vision, AI employee roster, personas, pricing draft, roadmap, glossary
│   ├── 01-Research/                # IndustryResearch, CompetitorAnalysis, BusinessWorkflows
│   ├── 02-Requirements/            # Functional, NonFunctional (HIPAA, passivity, done-without-a-person), UserStories, AcceptanceCriteria
│   ├── 03-Architecture/
│   │   ├── SystemArchitecture/  BackendArchitecture/  FrontendArchitecture/  DatabaseArchitecture/
│   │   ├── Security/               # security model, threat models, BAA list, PHI data flow
│   │   ├── PlatformBlueprint/ ★    # pointer to NextGen blueprint + list of rules adopted (§4)
│   │   └── ArchitectureDecisionRecords/   # ADR-001 … (§5)
│   ├── 04-Modules/                 # one folder per module, added when the module ships
│   ├── 05-UI-UX/                   # tokens/tokens.json, DesignSystem, ScreenInventory, Workflows, Mockups, Accessibility
│   ├── 06-API-Contracts/           # API conventions, status codes ★, event schemas
│   ├── 07-Database-Design/
│   ├── 08-Testing/                 # test strategy, golden conversation suites
│   ├── 09-Deployment/Runbooks/     # deployment, incident-response, data-recovery, phi-incident
│   ├── 10-EngineeringStandards/    # coding, async rules ★, testing, API, observability, code-reviewers.md
│   └── 11-Agent/                   # agent-policy.md, tool-permissions.md, task-contract.schema.json, evaluation-cases/
│
├── .ai/                            # developer-agent configuration: rules, agents, workflows, prompts, templates, standards
├── .claude/settings.json           # thin adapter → .ai/ and AGENTS.md
│
├── infrastructure/                 # cloud resources only (OpenTofu); no Kubernetes manifests here
│   ├── providers/
│   │   ├── azure/                  # ACTIVE: AKS, PostgreSQL Flexible Server, Blob, cache, Key Vault, private endpoints, monitoring
│   │   └── aws/                    # PLACEHOLDER: portability mapping only (README + module interfaces); never applied
│   ├── docker/                     # one Dockerfile per host: api, bff, continuous_worker, scheduler, workflow_worker, intelligence; one per web app (marketing-web, admin-web, main-web); mobile has no image (Expo EAS)
│   └── environments/               # OpenTofu variable sets: dev, stage, prod (Azure)
│
├── .azuredevops/
│   ├── pull_request_template.md    # acceptance criteria, ADR link, security impact, rollback plan
│   └── pipelines/                  # ci-backend, ci-frontend, security, deploy, templates/
│
└── scripts/
    ├── setup/  database/  build/  deployment/
    └── compliance/                 # check-no-phi.sh, check-migrations-immutable.sh
```

---

## 3. What each part owns

| Area | Owns | Rule |
|---|---|---|
| `hosts/` | Process entry points: api, bff, continuous_worker, scheduler, workflow_worker, optional intelligence | A feature is never a reason for a new host |
| `platform/` | Cross-cutting capabilities every module uses | Platform never imports a module |
| `modules/<name>/contract.py` | The only surface another module may import | Module A never imports B's domain, application or infrastructure |
| `modules/<name>/domain` | Entities and rules | No FastAPI, SQLAlchemy or vendor imports |
| `integrations/` | Vendor adapters behind `ports.py` | Vendor SDK types never leave the adapter |
| `ai/` | Product AI runtime | All model calls go through `ai/gateway`; agents use `ai/tools` only |
| `database/` | Three databases, each with its own Alembic line: `control_plane/` (one shared registry/routing DB), `platform/` (one shared jobs/workflow DB), `tenant/` (one DB per tenant); plus shared conventions, roles, PHI register, drills | Schema is written as DDL; database-per-tenant is the isolation boundary; RLS is not the v1 tenancy model. Migrate in order control_plane → platform → tenant fleet. Control-plane and platform DBs never hold tenant business data |
| `contracts/` | OpenAPI and event schemas | CI fails on drift; breaking change = new version |
| `ui/` | Four apps: `marketing-web` (Marketing), `admin-web` (Admin), `main-web` (Main), and `mobile` (Mobile, React Native/Expo); shared `packages/` | Each app deploys independently; marketing has no authenticated session; admin and main keep separate authorization boundaries; Server is authoritative for permissions; UI gates are UX only |
| `AIDocs/` | Product, requirements, architecture, ADRs, standards | A divergence from the NextGen blueprint needs an ADR |
| `.ai/`, `AGENTS.md`, `AIDocs/11-Agent` | How developer agents work in this repo | Separate from the product AI runtime |

---

## 4. Blueprint rules carried over

These are adopted as-is under the canonical database-per-tenant model. Each becomes a page under `AIDocs/10-EngineeringStandards/` or `03-Architecture/`.

| Rule | Source |
|---|---|
| Tenant resolved server-side before auth; services never read the HTTP context | [01 §5](./01-platform-architecture.md) |
| Real HTTP status in `ApiResponse`; validation 400 (never 422); stale token 409; quota 402; rate limit 429 + `Retry-After` | [01 §7](./01-platform-architecture.md), [16 §2](./16-tenant-lifecycle-and-control-plane.md) |
| Permission catalog with Deny/Read/Write, deny wins, ≤ 30 s snapshot staleness, fail closed; record checks after load; `x-required-permission` in OpenAPI | [09](./09-security-and-rbac.md) |
| Transactional outbox, at-least-once, idempotent handlers, inbox dedupe, dead letter with audited replay | [01 §9](./01-platform-architecture.md) |
| Never-store list: prompts, completions, OCR text, OTP, tokens never in logs, traces, metrics, cache keys, payloads, audit detail, or error bodies. Application transcripts may be retained only as explicitly classified/encrypted tenant data under retention/access controls; that does not authorize PHI to be sent to an AI provider. | [19 §2](./19-data-protection-and-compliance.md), ADR-006 |
| Data classification tiers; regulated fields encrypted with a per-tenant key; crypto-shredding on offboarding | [19 §1, §3–§5](./19-data-protection-and-compliance.md) |
| Append-only, hash-chained audit with a trigger that raises on UPDATE/DELETE | [19 §8](./19-data-protection-and-compliance.md) |
| Egress guard for every tenant-supplied URL (webhooks, integrations) | [19 §9](./19-data-protection-and-compliance.md) |
| Expand/contract migrations; app runs on schema N-1 and N; banned operations checked in CI | [17 §5.2](./17-tenant-fleet-data-access.md), [22 §2](./22-release-and-change-management.md) |
| Async rules: nothing blocks the event loop; CPU work leaves the api; timeouts and bounded fan-out | [21](./21-python-runtime-rules.md) |
| `tenant_key` on every log/span, never a metric label | [17 §8.2](./17-tenant-fleet-data-access.md) |
| Readiness never depends on a single tenant's data | [20 §5](./20-reliability-dr-and-slos.md) |
| SLOs, restore drills as a release gate, runbooks per alert | [20](./20-reliability-dr-and-slos.md) |
| UI design language, command palette, visual regression, Web Vitals budgets | [14 §1a](./14-design-system-and-quality.md) |

---

## 5. Approved architecture decisions (ADR-001…010)

The following decisions were reviewed and approved by the project owner on 2026-11-18. ADR-004 approves Azure as the strategic cloud; SKUs, topology and budget remain implementation gates. ADR-011–013 (Azure Blob, per-tenant email integrations, Azure Managed Redis) are accepted — see `../ApplicationDecisions/ADR-011-013_AZURE_BINDINGS.md`.

| ADR | Topic | Approved decision | Status |
|---|---|---|---|
| 001 | Application/backend shape | Python modular monolith; business modules are not split into microservices by default. Use the canonical deployable process boundaries: Api, Bff, ContinuousWorker, Scheduler, WorkflowWorker, and optional Intelligence worker. | **Approved** |
| 002 | Tenancy | Database-per-tenant. Shared control plane stores routing/placement metadata only. Shared-database/RLS tenancy is not the v1 model. | **Approved** |
| 003 | Identity | Ory Hydra with platform-owned login experience; Authorization Code + PKCE for people, MFA/passkeys, tenant-bound identity, BFF cookie sessions for browser apps, secure native token storage/DPoP for mobile. | **Approved** |
| 004 | Cloud and hosting | Azure strategic cloud with hybrid reuse of suitable existing foundations; new platform compute and PostgreSQL data plane isolated; existing .NET/MySQL unchanged; AWS is a portability mapping only; no Render production dependency. | **Approved direction** (SKUs/budget gated) |
| 005 | Background work and messaging | PostgreSQL transactional outbox, inbox/idempotency, PostgreSQL-backed jobs and SQL leases first. RabbitMQ is optional and requires a documented scale/decoupling trigger. Valkey remains the shared cache/realtime substrate. | **Approved** |
| 006 | PHI, transcripts, and AI | Tenant transcripts may be retained only as classified, encrypted tenant data with access, retention, audit, and deletion controls. AI/model calls go through the governed AI gateway and approved BAA-covered vendors where applicable. This approval does not override the regulated-data boundary: no PHI is sent to a model unless a separate explicit policy, legal/contractual approval, and technical controls authorize that exact use case. No sensitive content in logs, traces, metrics, cache keys, messages, job payloads, audit details, or error bodies. | **Approved** |
| 007 | Database migrations | Forward-only production migrations with expand/contract compatibility, migration review, upgrade-from-previous tests, and restore/PITR procedures. Downgrade bodies are not a production rollback strategy. | **Approved** |
| 008 | Frontend applications | Four independently deployable apps: Marketing Web, Admin Portal, Main Application, and Mobile App (React Native/Expo). Share design-system/auth/API/permission packages; keep admin/main authorization boundaries separate; no extra backend service or cluster is implied. | **Approved (revised)** |
| 009 | Engineering toolchain | Python 3.14, Ruff, mypy strict/ratchet, pytest, import-linter; OpenAPI-generated TypeScript clients with Orval; OpenTelemetry as the telemetry contract. CI provider remains an organization-level choice and is independent of cloud provider selection. | **Approved** |
| 010 | Vendor and BAA governance | Maintain a vendor/service BAA and data-flow register. No real PHI may flow to a vendor until service eligibility, executed BAA where required, configuration, access, retention, and incident obligations are verified. | **Approved** |

### ADR-004 cost-model assumptions

Authoritative assumptions, incremental cost model and gates are in `../ApplicationDecisions/ADR-004_AZURE_STRATEGIC_CLOUD_INCREMENTAL_COST_MODEL.md`. Summary:

- 25 production tenants in the existing Azure region (East US used only for list-price illustration).
- Database-per-tenant: 25 logical tenant databases plus platform/control (and Hydra) databases on one zone-redundant HA PostgreSQL 18 Flexible Server in v1 — not 25 billed servers.
- Incremental planning envelope ~$2,400/month, provisional ceiling $3,100/month; existing .NET/MySQL costs excluded.
- RabbitMQ excluded (ADR-005). Second-region DR excluded; geo-redundant backup is a provisioning-time decision.

---

## 6. Reconciliation against the canonical platform

This repository structure is application-specific; it does not define a second platform baseline. Apply the following canonical bindings:

| Area | Binding for this repository |
|---|---|
| Tenancy | Database-per-tenant; shared control plane only for registry/routing/placement metadata |
| Hosts | Api, Bff, ContinuousWorker, Scheduler, WorkflowWorker, optional Intelligence worker |
| Messaging/jobs | PostgreSQL outbox/inbox + PostgreSQL job store and SQL leases; RabbitMQ only after its adoption trigger is met |
| Cache | Valkey-compatible managed cache in production; local Valkey in Compose |
| Identity | Ory Hydra + platform login app; PKCE, MFA/passkeys, BFF for browser, DPoP/secure storage for mobile |
| Cloud | Azure strategic cloud; Kubernetes/GitOps; Azure provider overlays; AWS retained as portability mapping; no Render production dependency |
| CI/tooling | Ruff, mypy, pytest, import-linter, Orval, OpenTelemetry; CI host is independent of cloud |
| Frontends | `marketing-web`, `admin-web`, `main-web`, `mobile` |
| AI | Governed AI gateway and approved provider routes; transcript storage policy does not automatically permit PHI disclosure to a model |

The earlier proposal's `render.yaml`, `infrastructure/render`, shared-database/RLS migrations, three-host deployment, single web app, and “Render + AWS” production split are superseded and must not be used as implementation instructions.

---

## 7. Risks to address in the first sprint

1. **Tenant isolation failure:** enforce server-side tenant resolution, bounded per-tenant connection budgets, tenant-aware storage keys, and cross-tenant isolation tests for every tenant-scoped store.
2. **Duplicate scheduled jobs:** two scheduler instances fire twice. Use a lease or single-instance deploy.
3. **PHI leakage through AI and telemetry:** transcripts and prompts must never reach logs, Sentry or non-BAA vendors. `check-no-phi` in CI plus runtime redaction.
4. **Undefined client login:** blocks every client-facing screen; decide in ADR-003 first.
5. **Vendor BAAs:** no real patient data in any environment until ADR-010 is complete.

---

## 8. Next steps

1. Treat ADR-001–010 as approved (ADR-004 as Azure direction). Run the ADR-004 §7 gates — inventory, calculator, load test, BAA review — and make the ADR-013 cache SKU choice before provisioning.
2. Create the fresh repository with this tree; only `tenants` implemented.
3. Write ADR-001…010 and the carried-over standards (§4) into its `AIDocs/`.
4. Implement the skeleton: canonical hosts, platform packages, tenant registry/provisioning, the three database lines (`database/control_plane`, `database/platform`, `database/tenant`), isolation tests, CI pipelines, and the four frontend shells (marketing-web, admin-web, main-web, mobile).
5. Then start the first product module (`brain` or `employees`).
