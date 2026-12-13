# Full-stack platform blueprint (Python + PostgreSQL + React)

**Status: Decided** (2026-11-17).  

| Layer | Of record |
|---|---|
| Backend | **Python + PostgreSQL** |
| Frontend | **React web + Expo mobile** (`ui/`) |
| Historical .NET + SQL Server | **Reference-only** (not required for a fresh repo) |

Governing ADR: [014-python-postgres-backend-of-record.md](../Decisions/014-python-postgres-backend-of-record.md).

This folder is the **complete infra blueprint** — backend, frontend, data, security, deploy — so the base can be created in a **fresh repository** or cut over in-place without rediscovering stages.

## Locked decisions

| Topic | Decision |
|---|---|
| Scope | Full-stack base platform (API + workers + portals + mobile + deploy) |
| Database | PostgreSQL 18 (19 once 19.1 ships), **database-per-tenant** + Platform DB |
| v1 scale | **One cluster per region, ≤ 100 tenants** ([017](../Decisions/017-single-infrastructure-v1-scope.md)); fleet docs 17/18 are the growth design |
| Repo | Fresh repo **or** same monorepo; layout in [03](./03-repository-structure.md) / [15](./15-deploy-infra-and-local-dev.md) |
| Frontend | `ui/` pnpm monorepo; stack frozen in [11](./11-frontend-architecture.md) |
| Delivery | Docs first → build in one program of work |
| RBAC | `auth_feature` / `auth_functionality` / grants with Deny·Read·Write |

## Document index

### Core platform

| Doc | Job |
|---|---|
| [01-platform-architecture.md](./01-platform-architecture.md) | Language-agnostic platform rules |
| [02-tech-stack-python-postgres-react.md](./02-tech-stack-python-postgres-react.md) | Chosen stacks (backend + frontend summary) |
| [03-repository-structure.md](./03-repository-structure.md) | Monorepo / fresh-repo tree + dependency rules |
| [04-capability-parity-inventory.md](./04-capability-parity-inventory.md) | Historical .NET → must-port checklist |
| [05-data-model-and-schema.md](./05-data-model-and-schema.md) | Postgres schema rules + entity contracts |
| [05a-module-table-contracts.md](./05a-module-table-contracts.md) | Every table's columns, types, and constraints — the fresh-repo source of schema |
| [06-improvements-and-launch-readiness.md](./06-improvements-and-launch-readiness.md) | Improvements, build waves, scale/resilience gates, verify gates |
| [08-hosts-modules-and-runtime.md](./08-hosts-modules-and-runtime.md) | Hosts, modules, runtime paths, fleet workers, health, realtime, workflow |
| [09-security-and-rbac.md](./09-security-and-rbac.md) | Authn, grants, RBAC catalog, API keys |
| [10-base-capability-matrix.md](./10-base-capability-matrix.md) | Must / Should / Good with Status + Evidence (platform + UI + modules) |

### Frontend (complete UI base)

| Doc | Job |
|---|---|
| [11-frontend-architecture.md](./11-frontend-architecture.md) | UI stack, apps, packages, ownership, “UI base done” |
| [12-ui-apps-packages-and-patterns.md](./12-ui-apps-packages-and-patterns.md) | Features, screen patterns, grid/forms, portal inventory |
| [13-ui-contracts-auth-and-data.md](./13-ui-contracts-auth-and-data.md) | Session, API client, cache, realtime, files, jobs |
| [14-design-system-and-quality.md](./14-design-system-and-quality.md) | Tokens, a11y, visual checklist, UI verify gates |

### Deploy / infra

| Doc | Job |
|---|---|
| [15-deploy-infra-and-local-dev.md](./15-deploy-infra-and-local-dev.md) | Compose, images, K8s, edge posture, local dev, release, fresh-repo bootstrap |

### Operating a fleet of tenants

| Doc | Job |
|---|---|
| [16-tenant-lifecycle-and-control-plane.md](./16-tenant-lifecycle-and-control-plane.md) | Provision, suspend, retire, offboard, and the control-plane state machine |
| [17-tenant-fleet-data-access.md](./17-tenant-fleet-data-access.md) | Connection budget, engine cache, PgBouncer, fleet migration and definition-sync runner |
| [18-tenant-placement-residency-and-cost.md](./18-tenant-placement-residency-and-cost.md) | Which cluster a tenant lands on, residency constraints, cost per tenant |

### Security, reliability, and change

| Doc | Job |
|---|---|
| [19-data-protection-and-compliance.md](./19-data-protection-and-compliance.md) | Data classification, key hierarchy and rotation, audit integrity, egress safety |
| [20-reliability-dr-and-slos.md](./20-reliability-dr-and-slos.md) | SLOs, error budgets, backup/restore, RPO/RTO, degraded modes |
| [21-python-runtime-rules.md](./21-python-runtime-rules.md) | Async discipline, CPU-bound work, process pools, event-loop rules |
| [22-release-and-change-management.md](./22-release-and-change-management.md) | Expand/contract schema change, versioning, rollback, release process |

### First application

| Doc | Job |
|---|---|
| [03-repository-structure.md](./03-repository-structure.md) | **Final** repository structure for connect-answer-ai (AI Employees), the first application, built as a fresh repo. It supersedes the former Proposed-Structure-refined.md and the earlier generic 03 |

Extended UI design intelligence (optional copy into a fresh repo): [AIDocs/UIArchitecture](../UIArchitecture/README.md).

## Decisions behind this blueprint

| ADR | Decides |
|---|---|
| [014-python-postgres-backend-of-record.md](../Decisions/014-python-postgres-backend-of-record.md) | Python + PostgreSQL as backend and database of record |
| [015-authorization-server-choice.md](../Decisions/015-authorization-server-choice.md) | Which authorization server implements the OAuth/OIDC grants |
| [016-tenant-placement-and-fleet-scale.md](../Decisions/016-tenant-placement-and-fleet-scale.md) | Tenant placement model and the fleet-scale envelope (growth target) |
| [017-single-infrastructure-v1-scope.md](../Decisions/017-single-infrastructure-v1-scope.md) | **v1 runs one cluster per region for ≤ 100 tenants**: what is built now, what is deferred, and each deferral's trigger |

## How to use (fresh repo)

1. Read **01** (rules) + **15** (what you will run).  
2. Read **ADR 017** (v1 scope) first, then **17** (fleet data access — its v1 note says which parts are built now), **19** (data protection), and **20** (reliability and SLOs) **before** scaffolding. Connection budget, key hierarchy, and degraded-mode behaviour are structural; they are expensive to retrofit into a platform that already has tenants.  
3. Read **16** and **18** before writing the tenant provisioner.  
4. Read **09** + **05** + **05a** before schema and auth. **05a** is the column source — a fresh repo never reads a .NET tree.  
5. Read **11–14** before scaffolding `ui/`.  
6. Use **10** as acceptance (fill Status + Evidence as rows land); **06** as build order and as the scale/resilience gates.  
7. Use **02**, **03**, **08**, **21** while scaffolding; **22** once you have something to release.  
8. Use **04** only for parity against the old .NET landings.

Status words: **Observed**, **Decided**, **Open**, **Application-specific**.

## Out of scope

- Product domain modules (patients, orders, claims, …) — **Application-specific**.  
- Rewriting MyOfficeAnswer in place.  
- A second frontend stack (Next.js/Blazor/MUI co-primary).

## Team notes

_Blueprint expanded 2026-11-17 with full frontend + deploy docs for fresh-repo creation._
