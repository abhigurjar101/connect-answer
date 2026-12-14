# 15 — Deploy, infrastructure, and local development

**Status: Decided** (2026-11-17). Completes the blueprint for a **fresh full-stack repo**: backend + frontend + runtime dependencies.  
Rules: [01](./01-platform-architecture.md). Stack: [02](./02-tech-stack-python-postgres-react.md). Tree: [03](./03-repository-structure.md).

---

## 1. Fresh-repo top level (target)

```text
{repo}/
├── AIDocs/                 # this blueprint + decisions
├── backend/                # Python platform
├── ui/                     # React + Expo
├── db/postgres/            # Alembic Tenant + Platform
├── deploy/
│   ├── docker/
│   └── k8s/
├── tools/                  # verify, start-dev, new-module, deploy
├── .cursor/                # rules + skills
└── README.md
```

No .NET `src/` is required to start. Historical reference may live elsewhere.

---

## 2. Runtime dependency matrix

| Service | Role | Local | Production |
|---|---|---|---|
| PostgreSQL 18 | Control plane + Platform + each tenant DB — **one cluster per region in v1** ([017](../Decisions/017-single-infrastructure-v1-scope.md)) | Compose | Managed Postgres |
| PgBouncer ≥ 1.24 | Pooling for many tenant DBs; one transaction-mode listener in v1 | Optional local | **Required** for the `api` path |
| RabbitMQ 4.2 | Durable messaging; **quorum queues** only | Compose | Managed / HA |
| **Valkey** | Cache L2 + realtime backplane (BSD-3; Redis 8's AGPL/SSPL terms fail the license policy in [22 §7](./22-release-and-change-management.md)) | Compose | Managed |
| Object storage | Local disk or MinIO | Compose MinIO / bind mount | S3-compatible / Azure Blob |
| Api | HTTP API | `:5080` (or chosen) | Ingress |
| Bff | Cookie session | `:57088` (or chosen) | Ingress same-site |
| ContinuousWorker | Outbox/handlers | Compose | Deployment |
| Scheduler | Jobs | Compose | Deployment |
| WorkflowWorker | Workflows | Compose | Deployment |
| Intelligence | OCR/ML | Compose profile `ai` | Deployment (internal only) |
| main-web / admin-web | Static + nginx | Vite dev / nginx image | CDN/ingress |
| mobile | Expo | Expo start | Store / EAS (**Application-specific**) — OTA for JS-only changes, store build for native, SDK, or minimum-version changes ([13 §2](./13-ui-contracts-auth-and-data.md)) |

Production refuses in-memory broker and in-memory scheduler.

---

## 3. Compose profiles (local)

| Profile | Starts |
|---|---|
| default | Postgres, Redis, RabbitMQ, Api, Bff, workers (non-AI) |
| `web` | + portal nginx images or host-mounted Vite preview |
| `ai` | + intelligence worker + shared storage volume |
| `full` | all of the above |

Shared volume for OCR staging: intelligence + ContinuousWorker mount the same Local storage root.

---

## 4. Container images

One image per process:

- `api`, `bff`, `continuous-worker`, `scheduler`, `workflow-worker`, `intelligence`  
- `main-web`, `admin-web` (nginx serving static + CSP + `/version.json`)

Build: digest-pinned publish script; smoke `/health/live` and portal `/version.json`.

---

## 5. Kubernetes / overlays

| Overlay | Intent |
|---|---|
| `base` | Deployments, services, configs skeletons |
| `local` | Dev mirrors |
| `staging` | Shared non-prod |
| `production` | HA, secrets from vault, no Dev OpenAPI UI |

Secrets: connection strings, signing keys, SMTP, Twilio, intelligence API key — never in git.

---

## 6. Environment configuration

| Concern | Mechanism |
|---|---|
| Backend | env + pydantic-settings; per-host overlays |
| Web | build-time `VITE_*` / runtime `config.json` or `/config.js` as Decided in app-config |
| Tenant DB map | registry references → secret store |
| CORS | Bff/Api allow portal origins only |
| Cookies | Secure, HttpOnly, SameSite per Bff rules |

---

## 7. Networking and security edge

| Rule | Detail |
|---|---|
| TLS | Terminated at ingress (**Application-specific** certs) |
| CSP | Portals ship strict CSP; branding must remain CSP-safe |
| Intelligence | Cluster-internal; API key; **not** on public ingress |
| Admin vs main | Separate origins or paths; both via Bff (cookie session is **Must** for web portals) |
| Rate limit | Sign-in and sensitive anon endpoints; per-tenant limits are enforced in the app, not only at the edge ([01 §10](./01-platform-architecture.md)) |

### API gateway / WAF posture (**Should**)

An edge gateway in front of the public surface, not a replacement for in-app controls.

| Concern | Rule |
|---|---|
| Placement | Gateway or WAF terminates the public ingress for Api, Bff, and portals. Internal hosts (workers, intelligence) are never exposed through it |
| Managed ruleset | OWASP core ruleset in blocking mode for the public surface, with per-rule exceptions recorded rather than the ruleset disabled |
| Coarse protection | IP reputation, bot and crawler rules, request-size and header-count caps, and a global burst limit — all **above** the per-tenant limits the application enforces |
| What it must not own | Authentication, authorization, tenant resolution, and per-tenant quotas stay in the application. A gateway rule is defence in depth and may be bypassed by an internal caller |
| Partner surface | A public or partner API is published through the gateway with API-key authentication, its own documentation, and its own rate-limit tier ([09 §6](./09-security-and-rbac.md)) |
| Observability | Gateway logs carry the same correlation id as the application so a blocked request can be traced |

---

## 8. Local development workflow

```text
1. tools/start-dev  →  Postgres/Redis/RabbitMQ + Api (+ Bff)
2. pnpm --dir ui dev  →  main-web / admin-web
3. optional: COMPOSE_PROFILES=ai for intelligence
4. optional: Expo mobile against Api/Bff URL
```

Bootstrap:

1. Initialize platform schema  
2. Provision demo tenant (Alembic tenant + definition sync)  
3. First-admin bootstrap  
4. Login via Bff or Api as documented  

---

## 9. Verify and release gates

| Script | Checks |
|---|---|
| `tools/verify-backend` | ruff, mypy (whole repo, per-package ratchets), pytest, import-linter |
| `tools/verify-ui` | frozen lockfile, lint, unit, supply audit, typecheck |
| `tools/verify-release` | backend + ui + SBOM/audit + image build optional |
| `tools/verify-e2e` | hosts up, health, login smoke, one grid/form path |
| `tools/deploy` | profile `local` \| `staging` \| `production` |

---

## 10. Operability runbooks (Must exist as docs)

- Backup / restore Postgres (control plane + tenant DBs)  
- Key / signing cert rotation  
- Tenant provision / suspend / retire  
- Dead-letter replay  
- Portal rollback (`/version.json` + prior image)  

---

## 11. OneClickDeploy shape

Profiles mirror historical OneClickDeploy:

- Publish images with digest  
- Apply Compose or Kustomize overlay  
- Health gate Api + portals  
- Mobile against deployed Api via helper script (store publish out of scope)

---

## 12. Fresh-repo bootstrap checklist

1. Copy/adapt `AIDocs/PythonPlatform` + Decisions 002–010 UI ADRs + 014, 015, 016.  
2. **Schema contracts come from [05a](./05a-module-table-contracts.md).** Write the first Alembic revisions from that page — do not copy, clone, or consult a .NET `src/` or `db/Tenant` tree.  
3. Scaffold `backend/` Wave A ([06](./06-improvements-and-launch-readiness.md)).  
4. Scaffold `ui/` packages + three apps from [11](./11-frontend-architecture.md)–[14](./14-design-system-and-quality.md).  
5. Add `deploy/docker` + `tools/start-dev`.  
6. Wire OpenAPI codegen Api → `ui`, including the generated permissions map ([09 §5](./09-security-and-rbac.md)).  
7. Green `verify-backend` + `verify-ui` before feature sprawl.

---

## Neighbor

- Launch waves: [06](./06-improvements-and-launch-readiness.md)  
- UI quality: [14](./14-design-system-and-quality.md)
