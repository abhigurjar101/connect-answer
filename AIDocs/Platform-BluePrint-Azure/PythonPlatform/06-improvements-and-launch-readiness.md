# 06 — Improvements and launch readiness

**Status: Decided** as the launch plan for the Python base blueprint (2026-11-17).  
Parity list: [04](./04-capability-parity-inventory.md). Acceptance matrix: [10](./10-base-capability-matrix.md).

Goal: build the **entire Python base infra in one program of work** using this blueprint — without rediscovering .NET stages one-by-one.

---

## 1. Improvements vs the .NET base (bake in from day one)

| Improvement | Why |
|---|---|
| PostgreSQL + Alembic | Simpler cross-platform ops; partial indexes; JSONB when needed |
| RBAC catalog with access levels | Use `auth_feature` / `auth_functionality` from the start — skip legacy binary `permission` cutover |
| Async I/O default | FastAPI + async SQLAlchemy + httpx |
| Single language for SoR + intelligence | Remove .NET↔Python bridge complexity for OCR/jobs |
| import-linter + ruff + mypy | Fast architecture/quality gates |
| uv workspaces | Fast, reproducible Python monorepo |
| Metadata-only AI contracts as default | Already Decided; easier when all workers are Python |
| Pydantic as API+validation SSOT | Fewer DTO/validator drifts |
| Explicit Production guards early | Refuse in-memory bus/scheduler from first Production profile |
| PgBouncer in deploy templates | Connection hygiene under DB-per-tenant |

---

## 2. Gaps to close while porting (do not leave Open without a ticket)

From .NET follow-ons / Open items — treat as Python launch backlog:

| Gap | Launch expectation |
|---|---|
| Privacy retention orchestration | Should — after legal hold |
| Webhooks admin retry UI | Should |
| Notifications cookie WebSocket via BFF | Should |
| Localization message packs / RTL | Should |
| Reporting admin polish / KPI boundaries | Must for reporting module depth per 10 |
| Approvals multi-step / SLA | Should (Phase 1 inbox is Must) |
| SCIM / OIDC JIT | Should |
| API-key admin UX | Should |
| Shared job-status store | Should |
| Bounce one-click unsubscribe UX | Should |
| Dead-letter admin + replay (API and admin-web) | Should |
| Metering (`usage_event` / `usage_rollup` + billing export seam) | Should |
| Support impersonation with dual-subject audit | Should |

---

## 3. Non-functional readiness gates

| NFR | Gate |
|---|---|
| Security | No secrets in logs; token redaction; permission tests; cross-tenant isolation tests |
| Reliability | Outbox claim/recovery tests; workflow lease tests; Production guard tests |
| Performance | Server-side paging only for grids; bounded dispatcher batches |
| Operability | live/ready; structured logs; OTLP; runbooks for backup/restore & key rotation |
| Maintainability | Module template; architecture tests green; public contract baseline |
| Privacy | Metadata-only AI; DSAR export/erase fan-out; legal hold |

### Scale and resilience testing

Correctness tests prove one tenant works. These prove the **fleet** works. Each is a release gate, not an optional exercise.

#### Named load scenarios

| Scenario | Shape | Pass threshold |
|---|---|---|
| `api-read` | Authenticated grid list, server paging, warm cache | p95 < 300 ms, error rate < 0.1 % at the target RPS |
| `api-write` | Create + update with concurrency token | p95 < 500 ms, zero lost updates, 409 only on real conflicts |
| `auth-login` | Authorization Code + PKCE through the Bff | p95 < 800 ms, no lockout false positives |
| `outbox-burst` | 50k messages queued across tenants | Fully drained within the stated dispatcher window, no duplicate side effects |
| `report-export` | Concurrent export jobs | Api event loop p95 unchanged (work is off the loop), jobs complete or queue — they do not fail |
| `document-upload` | Upload + scan + OCR | Scan backlog bounded; no request thread blocked on a scanner |

Record the target RPS and tenant mix with the result. A threshold without a stated load is not a result.

#### Scale test (release gate)

Provision **100 synthetic tenants on the single v1 cluster** — about 3× the expected launch fleet ([ADR 017](../Decisions/017-single-infrastructure-v1-scope.md)). Before acting on any 017 growth trigger, re-run at 3× the live tenant count; the 1 000-tenant, two-cluster run in [ADR 016](../Decisions/016-tenant-placement-and-fleet-scale.md) is the gate for the full fleet envelope. Then measure:

| Measure | What it must show |
|---|---|
| Connection usage | Peak connections stay inside the budget in [17](./17-tenant-fleet-data-access.md) with every tenant active |
| Migration wall-clock | Full fleet migration and definition sync complete inside the stated maintenance window, with per-tenant failures quarantined rather than aborting the run |
| Dispatcher lag | Outbox age p95 stays under the stated target with all tenants producing |
| Idle cost | Dormant tenants hold no open connections and no per-tenant timer |

The measured numbers become the supported v1 envelope in [ADR 017](../Decisions/017-single-infrastructure-v1-scope.md) and [08 §6](./08-hosts-modules-and-runtime.md).

#### Chaos cases

| Fault | Expected degraded behaviour |
|---|---|
| Broker down | Writes still commit; outbox rows accumulate; dispatcher retries with backoff; no data loss; pod stays ready |
| Redis down | Authorization **fails closed**; cache-backed reads fall back to the database or degrade explicitly; realtime sheds to polling |
| One tenant DB unreachable | Only that tenant gets errors; its circuit breaker opens; every other tenant is unaffected; **no pod becomes unready** ([08 §7](./08-hosts-modules-and-runtime.md)) |
| Object storage unreachable | Upload and download fail cleanly with a retryable status; metadata stays consistent with storage |
| Intelligence worker down | OCR jobs queue and retry; document upload still succeeds; no browser ever waits on it |
| Scheduler pod killed mid-fire | Lease expires and another instance picks the trigger up; misfire policy is honoured; no duplicate business effect |

#### Test data and tenants

- Seeded tenants are created by the same provisioner as production — never by a hand-written SQL fixture, or the test stops proving provisioning works.
- A seed set defines: two isolation tenants, one large tenant for load, and the bulk fleet for the scale test.
- **Staging carries 10–20 synthetic tenants at all times, one of them large** ([ADR 017](../Decisions/017-single-infrastructure-v1-scope.md)), and grows with production. A single-tenant staging environment cannot reproduce connection exhaustion, migration partial failure, or dispatcher lag.
- No production data, and no synthetic data shaped like a real patient identifier, enters a test environment.
- Teardown is a tenant **offboard** run ([16](./16-tenant-lifecycle-and-control-plane.md)), which doubles as a test of offboarding.

#### Dual-tenant isolation E2E (**Must**)

One end-to-end walk signs into tenant A and tenant B in the same run and asserts that A's records, documents, notifications, cached lookups, and storage keys are all invisible to B — through the real portals and the real Api, not a unit-test fake. This gate blocks launch on its own.

---

## 4. One-shot build order (recommended)

Execute as a single program with checkpoints — not as optional rediscovery:

### Wave A — Platform skeleton
1. Repo `backend/` workspace + hosts stubs + architecture tests  
2. Domain primitives (`ApiResponse`, clock, UUIDv7, tenant/user protocols)  
3. Postgres control plane + tenant provisioner + Alembic Tenant/Platform  
4. SQLAlchemy data layer + repository wrapper + UoW + soft delete + concurrency 409  
5. Api pipeline: tenant middleware, validation, errors, OpenAPI, health, rate limit  

### Wave B — Security
6. Users/roles tables + Ory Hydra + platform login/consent app + refresh rotation ([ADR 015](../Decisions/015-authorization-server-choice.md))  
7. RBAC catalog + permission dependency + snapshot cache  
8. Record authorization sample  
9. Bff cookie session — **required**; web portals do not launch on a browser token adapter ([13 §1](./13-ui-contracts-auth-and-data.md))  
10. Identity hardening + account lifecycle + MFA  

### Wave C — Operations core
11. Settings/features/refs + definition sync  
12. Outbox/inbox + RabbitMQ transport + Production guard  
13. Scheduler host + durable jobs  
14. Workflow lease runtime  
15. Cache + storage + audit writer + telemetry  

### Wave D — Product modules
16. Communication + SMS integration  
17. Notifications + realtime  
18. Documents + intelligence worker + OCR job  
19. Audit query/retention UI APIs  
20. Entitlements + integration registry + configuration  
21. Webhooks  
22. Approvals  
23. Reporting (export → viewer → schedules → dashboards)  
24. Search contract + Privacy/DSAR + localization  

### Wave E — Frontend base (can overlap late C / early D in a fresh repo)
25. Scaffold `ui/` pnpm workspace: `ui-web`, tokens, shell, showcase, `/patterns/*` ([11](./11-frontend-architecture.md)–[14](./14-design-system-and-quality.md))  
26. Auth-core + Bff cookie (or SPA adapter) + permission gates aligned to `auth_functionality`  
27. OpenAPI codegen → `api-contracts` / `api-client`; TanStack Query + cache-policy  
28. EnterpriseDataGrid + forms kit + one Sample list/form/detail/dashboard  
29. admin-web shells for Users/Roles/RBAC matrix (as APIs land)  
30. mobile Expo vertical slice (login + home + one list)  
31. `verify-ui` green (lint, unit, supply, typecheck, Playwright smoke)

### Wave F — Front door and ship
32. Contract freeze: Api OpenAPI ↔ ui typecheck in CI  
33. Compose/K8s/OneClickDeploy: Api + Bff + workers + portals (+ AI profile) ([15](./15-deploy-infra-and-local-dev.md))  
34. `verify-backend` + `verify-ui` + `verify-e2e` green  
35. Demo tenant provision + first-admin bootstrap + portal login walkthrough  

Stop conditions: any wave that changes tenancy, auth, or public contracts needs an explicit design note amendment in this folder.

---

## 5. Verify commands (target)

```text
# Backend
uv sync
uv run ruff check backend
uv run mypy backend          # whole repo; per-package strictness ratchets in pyproject
uv run pytest backend -q
uv run lint-imports   # import-linter

# UI (unchanged entry)
pwsh ./tools/verify-ui.ps1

# Release
pwsh ./tools/verify-release.ps1

# Optional live
pwsh ./tools/verify-e2e.ps1
```

Exact script bodies land with Wave A/E; this section is the acceptance shape.

### mypy scope (ratchet, not a carve-out)

`mypy` runs over the **whole** `backend` tree. Strictness is per package in `pyproject.toml` so an unchecked package is a recorded debt with a name, not an invisible gap:

| Package group | Setting |
|---|---|
| `packages/domain`, `packages/repositories`, every `modules/*/\*_contract` | `strict = true` — contracts are the public surface; an untyped contract defeats Pydantic-as-SSOT |
| `packages/security`, `packages/data`, `packages/infrastructure` | `disallow_untyped_defs = true`, warn on `Any` return |
| `modules/*/\*_service`, `hosts/*` | Default checking; ratchet up per package as it stabilises |
| `tests` | Default checking; never excluded wholesale |

Loosening a package requires an entry in `pyproject.toml` with a comment, so the ratchet only moves one way by accident-proofing. Keep this table and [02 §2.6](./02-tech-stack-python-postgres-react.md) in step.

---

## 6. Definition of “full-stack base launched”

1. All **Must** rows in [10](./10-base-capability-matrix.md) are Implemented & tested (platform **and** UI).  
2. Cross-tenant isolation tests pass for repositories and storage.  
3. Production profile refuses in-memory messaging/scheduling.  
4. main-web and admin-web sign-in against Python Api/Bff; access-denied works.  
5. UI “base done” criteria in [11 §6](./11-frontend-architecture.md) met.  
6. Sample module demonstrates outbox, job, permission, and grid list end-to-end in main-web.  
7. Intelligence OCR path returns metadata only; portals never call it directly.  
8. `verify-backend` + `verify-ui` + E2E smoke green.  
9. ADR 014 linked; fresh repo has no dependency on .NET `src/` (cutover: .NET marked reference-only).  
10. Dual-tenant isolation E2E passes through the real portals and Api (§3).  
11. Named load scenarios meet their thresholds at the stated RPS and tenant mix (§3).  
12. Scale test at 100 tenants on the single cluster passes, and its numbers are written into [ADR 017](../Decisions/017-single-infrastructure-v1-scope.md) as the supported v1 envelope (§3).  
13. Every chaos case produces its expected degraded behaviour — in particular, one unreachable tenant database leaves other tenants serving and no pod unready (§3).  
14. All six restore drills in [20 §11](./20-reliability-dr-and-slos.md) pass before the first production tenant is onboarded, with wall-clock per phase recorded.

---

## 7. Risk register (short)

| Risk | Mitigation |
|---|---|
| OpenAPI drift breaks ui/ | Contract tests + Orval in CI early (Wave E starts contract freeze mid D) |
| DB-per-tenant ops cost | Provision automation + PgBouncer + runbooks |
| Authorization server parity gaps | Port refresh-rotation and `acr_values` step-up tests first ([ADR 015](../Decisions/015-authorization-server-choice.md)) |
| Over-scoping domain modules | Keep Application-specific domains out of base launch |
| Fleet behaviour discovered late | Run the fleet scale test in staging from Wave C, not at the release gate |

---

## Neighbor

- Structure: [03](./03-repository-structure.md)  
- Matrix: [10](./10-base-capability-matrix.md)
