# 04 — Capability parity inventory

**Status: Decided** as the parity checklist for the Python base (2026-11-17).  
**Target priorities:** [10-base-capability-matrix.md](./10-base-capability-matrix.md).  
**Historical evidence:** [Architecture/progress.md](../Architecture/progress.md).

This page answers: *what the .NET base already shipped that the Python base must reproduce.*  
It is not a license to re-implement .NET APIs type-for-type when a clearer Python shape exists — **behavior and contracts** matter.

**A fresh repository does not need the .NET tree to use this page.** The “.NET evidence” column names where a behaviour was first proven; it is not a file you must open. Schema columns come from [05a](./05a-module-table-contracts.md), not from the SQL Server SSDT folder, and API shapes come from [01](./01-platform-architecture.md) / [09](./09-security-and-rbac.md). Read this page as a coverage checklist; skip it entirely in a greenfield build and use [10](./10-base-capability-matrix.md) instead.

Legend: **Must port** = required for base launch parity · **Should port** = soon after · **Adapt** = same idea, Postgres/Python shape · **UI keep** = already in `ui/`.

---

## 1. Foundation stages

| Stage / area | .NET evidence | Python parity |
|---|---|---|
| Scaffold / hosts | Api, Bff, ContinuousWorker, Scheduler, WorkflowWorker | **Must port** — [08](./08-hosts-modules-and-runtime.md) |
| Primitives | Clock, IdGenerator (UUIDv7), TenantContext, CurrentUser, ApiResponse, paging | **Must port** |
| Tenancy | Registry, X-Tenant-Key / verified host, schema provision | **Must port** — Postgres DB-per-tenant |
| Data access | Repository wrapper, UoW, replica optional, raw SQL/SP façade | **Must port** / **Adapt** (Alembic, async SQLAlchemy) |
| ModuleData | Optional module data assemblies | **Must port** |
| Module host facets | Api vs worker registrations | **Must port** |
| Identity principals | User, Role, UserRole, ExternalLogin, UserSession | **Must port** |
| RBAC | Legacy `permission` codes | **Adapt** → `auth_feature` / `auth_functionality` + access levels ([09](./09-security-and-rbac.md)) |
| OIDC grants | Password, refresh rotation, auth code+PKCE, client credentials | **Adapt** — auth code + PKCE is the default; password grant is dev-only ([09](./09-security-and-rbac.md)) |
| Permission sync | Definition sources on provision/start | **Must port** (auth feature/functionality sources) |
| Record authorization | Handler after load | **Must port** |
| Settings / features / refs | Stage 5 | **Must port** |
| Messaging | Outbox, inbox, RabbitMQ, dead letter | **Must port** |
| Scheduling | Durable jobs; Production guard | **Must port** |
| Workflow | SQL-leased runtime | **Must port** |
| Pipeline | Validation, mapping, resilience, rate limit, storage, audit writer, OTLP, live/ready | **Must port** |
| Storage | Local + blob adapter; tenant key rules | **Must port** |
| Cache | Tenant keys, version bump, optional Redis | **Must port** |
| Release | VERSION, SBOM/audit, images, Scalar/OpenAPI Dev-only | **Must port** |
| Architecture tests | Dependency rules | **Must port** (import-linter) |

---

## 2. Identity and account product

| Capability | Parity |
|---|---|
| Users / Roles admin APIs | **Must port** |
| First-admin bootstrap / initialize | **Must port** |
| Login / refresh / logout | **Must port** |
| User profile `/users/me` + password change | **Must port** |
| Identity hardening (lockout, session revoke, mutation audit) | **Must port** |
| Account lifecycle (forgot/reset/verify/invite) | **Must port** |
| MFA TOTP + WebAuthn APIs | **Must port** |
| BFF MFA step-up | **Must port** (with Bff) |
| Passkey portal UX | **Should port** (UI mostly exists / complete) |
| Login / security history | **Must port** |
| Service-account / API-key admin UX | **Should port** |
| SCIM / OIDC JIT | **Should port** (designed) |

---

## 3. Reusable platform modules

| Module | Parity |
|---|---|
| Communication (email, templates, delivery, SMS port) | **Must port** |
| Twilio SMS integration | **Must port** (or equivalent provider) |
| Notifications (durable + API + realtime soft-ping) | **Must port** |
| Documents (metadata, ACL, quarantine, scan seam) | **Must port** |
| Document OCR job + intelligence worker | **Must port** (metadata only) |
| Reporting (viewer, export, schedules, dashboards, builder) | **Must port** (depth per 10) |
| Approvals inbox Phase 1 | **Must port** |
| Entitlements + configuration admin | **Must port** |
| Webhooks outbound HMAC + inbound | **Must port** |
| Audit APIs + retention purge | **Must port** |
| Federated search contract | **Must port** |
| Privacy export/erase + legal hold | **Must port** |
| Localization catalogues + user prefs | **Must port** |
| Integration registry + admin | **Must port** |
| Sample module (notes, patterns) | **Must port** as template |

---

## 4. Intelligence (former Python sidecar)

| Capability | Parity |
|---|---|
| Ping/health | **Must port** |
| OCR pipeline (page route, preprocess, bbox) | **Must port** |
| Classify closed labels | **Must port** |
| Barcode / field extract digests | **Must port** |
| Durable `document_ai_job` + staging storage | **Must port** |
| Accuracy pack / ai-lab metadata | **Should port** |
| .NET Integration client | **Adapt** → in-platform client between Api/Worker and intelligence host |

---

## 5. Frontend / BFF

Full UI specification for fresh-repo build: [11](./11-frontend-architecture.md)–[14](./14-design-system-and-quality.md).

| Capability | Parity |
|---|---|
| main-web / admin-web / mobile | **Must ship** in base (scaffold + golden paths) |
| Feature manifests, permissions UX, grids, forms, `/patterns/*` | **Must ship** |
| Design tokens + ui-web + a11y/verify gates | **Must ship** |
| BFF cookie session | **Must port** backend Bff + auth-core UX |
| OpenAPI → Orval client | **Adapt** to FastAPI schema |
| Notifications realtime transport | **Adapt** to Python realtime + keep poll fallback |
| RBAC UI codes | **Adapt** to `auth_functionality` + access levels |

---

## 6. Deploy and verify

| Capability | Parity |
|---|---|
| Compose dependencies + hosts | **Must port** (Postgres not SQL Server) |
| Kustomize / OneClickDeploy profiles | **Must port** |
| verify-release / verify-ui / verify-e2e | **Must port** (Python commands) |
| Container health / version.json portals | **Must port** |

---

## 7. Intentionally not ported as-is

| Item | Disposition |
|---|---|
| SQL Server DACPAC / SSDT | Replace with Postgres + Alembic; columns come from [05a](./05a-module-table-contracts.md), so the SSDT folder is never a build dependency |
| EF Core SQL Server provider | SQLAlchemy + asyncpg |
| OpenIddict types in contracts | Authlib adapters stay private |
| Wolverine / Quartz APIs | Outbox + Taskiq (or Celery) equivalents |
| C# 14 repository extension properties | Python package extensions / typed wrapper properties |
| `src/AI` unloaded Microsoft Agent stack | Out unless a Python design asks |
| Mongo adapter | Optional later; not launch-blocking |
| Decision 012 “business stays in .NET” | **Superseded** by ADR 014 |

---

## Neighbor

- Must/Should product view: [10](./10-base-capability-matrix.md)  
- Improvements: [06](./06-improvements-and-launch-readiness.md)
