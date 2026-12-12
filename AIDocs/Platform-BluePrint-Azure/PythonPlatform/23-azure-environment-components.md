# 23 — Azure environment: components and versions

**Status:** Proposed for environment setup — 18 November 2026  
**Governing decisions:** ADR-004 (Azure, hybrid), ADR-005 (no broker in v1), ADR-011 (Blob), ADR-012 (email integrations), ADR-013 (Azure Managed Redis), ADR-003 (Ory Hydra)  
**Environments:** `stage` and `prod`. These are separate subscriptions or resource-group scopes with no shared data plane. Production is zone-redundant HA; staging is single-zone unless a test needs HA.

> **Version rule.** Pin the **minor** version in IaC/Helm and take patches through Renovate/GitOps. Every version below was checked on 18 Nov 2026; re-check at provisioning.

---

## 1. Azure platform services

| # | Component | Azure service / SKU | Version to use | prod | stage | Notes |
|---|---|---|---|---|---|---|
| 1 | Kubernetes | **AKS**, Standard tier (control-plane SLA) | **1.36.x** (GA; supported to **Jun 2027**). Move to 1.37 once GA in your region. Do **not** start on 1.34 (EOL Nov 2026) or 1.35 (EOL Mar 2027) | 3 zones; system + user node pools; cluster autoscaler | 1 zone; Free tier acceptable | Node OS: Azure Linux 3 or Ubuntu 24.04. Pin the OS SKU explicitly: Ubuntu 26.04 becomes the default with K8s 1.38 |
| 2 | PostgreSQL | **Azure Database for PostgreSQL – Flexible Server**, General Purpose (Dds v5) | **PostgreSQL 18** (minor versions applied by Azure; 18.3+ as of Apr 2026) | **Zone-redundant HA**, start at D4ds v5 | Single zone, D2ds v5 | One server per environment holds control_plane + platform + Hydra + one DB per tenant (ADR-002, 017). Geo-redundant backup: **decide at creation** (ADR-004 §4.5) |
| 3 | Vector search | **pgvector** extension (allow-list via `azure.extensions`) | **0.8.0.x** (Azure-managed) | ✓ | ✓ | Tenant DBs only |
| 4 | Connection pooling | **Built-in PgBouncer** on Flexible Server | **1.25.x** (Azure-managed) | ✓ | ✓ | Transaction mode, port 6432; set `pgbouncer.max_prepared_statements` > 0 in IaC. Dispatcher/scheduler/migrations use the direct DSN |
| 5 | Cache | **Azure Managed Redis**, Balanced tier | **Redis 7.4** (Microsoft upgrades during monthly patching) | HA; B1/B3/B5 from the load test | Single node, B1 | ADR-013: core commands only. Valkey **9.1.x** for local/CI |
| 6 | Object storage | **Storage account** StorageV2, Hot tier, private endpoint | n/a | ZRS, versioning, soft delete, customer-managed key, lifecycle | LRS | ADR-011 Azure Blob adapter. Separate account per environment |
| 7 | Container registry | **ACR Premium** (private endpoint) | n/a | ✓ | ← | Reuse the existing ACR only if repo-scoped permissions and separate pull identities are possible (ADR-004 §3) |
| 8 | Secrets and keys | **Key Vault** — Standard; **Premium** if per-tenant keys are HSM-backed | n/a | Separate vault per environment | ← | Pods read via Workload Identity + **Secrets Store CSI Driver** AKS add-on (AKS-managed, v1.5.x) |
| 9 | Workload identity | **Microsoft Entra Workload ID** + user-assigned managed identities | n/a | One identity per host/process | ← | No client secrets in pods. CI uses federated credentials |
| 10 | In-cluster L7 / ingress | **Application Gateway for Containers** (Gateway API, ALB Controller) | Latest ALB Controller chart | ✓ | ✓ | **Do not use Ingress-NGINX**: AKS support ends **30 Nov 2026**. Alternative: AKS app-routing Gateway API (Istio-based, GA Apr 2026) |
| 11 | Edge / WAF / CDN | **Azure Front Door Premium** + WAF policy (managed rules, bot protection) | n/a | ✓ | Standard tier acceptable | Public endpoints: `marketing-web`, `admin-web`, `main-web`, Bff, Api, Hydra. Confirm the origin pattern to AGC during network design |
| 12 | Networking | VNet + subnets (AKS nodes, AGC-delegated, private endpoints, PostgreSQL), **NAT Gateway**, **Private DNS zones**, NSGs | n/a | ✓ | ✓ | Reuse the hub/firewall/DNS from the existing landing zone where suitable (ADR-004 §3) |
| 13 | Observability | **Azure Monitor workspace** (managed Prometheus), **Container Insights**, **Log Analytics**, **Application Insights**; Azure Managed Grafana optional | n/a | ✓ | Shorter retention | Apps emit OTel → **OpenTelemetry Collector** in-cluster (redaction denylist) → Azure Monitor. Native OTLP ingestion for AKS apps is still **preview**; don't depend on it |
| 14 | Security posture | **Defender for Cloud**: Containers, Key Vault, Storage, open-source DBs; **Azure Policy for AKS** | n/a | ✓ | ✓ or CSPM only | — |
| 15 | Identity (workforce) | **Microsoft Entra ID** | n/a | Reuse | Reuse | Staff sign-in to `admin-web` federated through the platform login app (ADR-004 §10) |
| 16 | Email | **Microsoft Graph** via a multi-tenant Entra app registration (ADR-012) | Graph v1.0 API | ✓ | ✓ | No Azure email resource needed. Certificate held in Key Vault |
| 17 | DNS (public) | **Azure DNS** (or existing DNS) | n/a | ✓ | ✓ | Front Door managed certificates |
| 18 | CI/CD | **Azure DevOps Pipelines** with workload-identity-federation service connections | n/a | ✓ | ✓ | Builds and signs images → ACR; GitOps applies them. Pipelines never `kubectl apply` to prod |
| 19 | Cost governance | **Cost Management budgets**, tags, resource locks on prod data resources | n/a | $2,400/mo envelope, $3,100 ceiling (ADR-004) | per ADR-004 §4.2 | Alerts at 80% / 100% |

**Not provisioned in v1:** RabbitMQ (ADR-005), Temporal (02 §2.4), a second region / DR footprint (ADR-004 §4.4), Azure Communication Services (ADR-012 uses Graph), Azure OpenAI or any model provider (needs PD-1 / ADR-006 approval first).

---

## 2. In-cluster platform components (installed via GitOps)

| Component | Version to pin | Purpose | Notes |
|---|---|---|---|
| **Argo CD** (or Flux via the AKS GitOps extension) | **3.6.x** (supported lines 3.4–3.6) | Reconciles `deploy/` overlays | Argo CD ships a minor release every quarter, so plan quarterly upgrades |
| **Kyverno** | **1.19.x** (1.20 if GA at install) | Admission: cosign signature + SLSA provenance verification, pod security | Write policies in the **CEL-based** policy types; the legacy `ClusterPolicy` types are deprecated and slated for removal |
| **ALB Controller** | Latest chart | Programs Application Gateway for Containers from Gateway API resources | Gateway API CRDs at the version the chart requires |
| **OpenTelemetry Collector** (contrib) | Latest release, pinned | Traces/logs/metrics fan-in, PHI redaction, export to Azure Monitor | DaemonSet + gateway Deployment |
| **ClamAV** (`clamd` + `freshclam`) | **1.5.x** (latest 1.5.4); 1.4 LTS (supported to Aug 2027) if you prefer LTS | Malware scan for Documents | Needs ~1–2 GiB RAM for signatures; mirror signatures through a private cache |
| **Ory Hydra** (OSS) | **v26.2.x** (latest OSS line; 26.3.x builds are Enterprise-licence only) | OAuth2/OIDC server (ADR-003) | Own DB on the PG server. **Note:** the Resource Owner Password grant isn't in Hydra OSS, so the blueprint's "dev-only password grant" (01 §8) needs another dev path |
| **Platform login/consent app** | Our code | Hydra login + consent UI; Entra federation for staff | — |
| **cert-manager** | Optional | In-cluster mTLS certificates for the intelligence worker (19 §11) if no service mesh is used | Front Door/AGC handle public TLS |
| **KEDA** (AKS add-on) | AKS-managed | Optional: scale workers on backlog | Enable when worker load needs it |

---

## 3. Our workloads (one image per process — doc 03)

| Workload | Base image / runtime | Version | Kind | prod min replicas |
|---|---|---|---|---|
| Api | `python:3.14-slim` | **Python 3.14.x** (3.14.10, Oct 2026); Gunicorn + Uvicorn workers | Deployment | 2 |
| Bff | `python:3.14-slim` | same | Deployment | 2 |
| ContinuousWorker | `python:3.14-slim` | same | Deployment | 1–2 |
| Scheduler | `python:3.14-slim` | same | Deployment (lease-protected) | 1 |
| WorkflowWorker | `python:3.14-slim` | same | Deployment | 1–2 |
| Intelligence worker (optional) | `python:3.14-slim` + OCR libs | same | Deployment | 0–1 |
| Migration runner | `python:3.14-slim` | Alembic: control_plane → platform → tenant fleet | Job per release | — |
| `marketing-web`, `admin-web`, `main-web` | Build: **Node.js 26 LTS** (Active LTS since 28 Oct 2026, EOL Apr 2029); serve: nginx-unprivileged | React 19.2 / Vite 8 per doc 02 | Deployment (or static origin behind Front Door) | 2 each |
| `mobile` | Expo / EAS — not hosted on Azure | Expo SDK per doc 02 | — | — |

Local/CI only: PostgreSQL 18 + pgvector, **Valkey 9.1.x**, MinIO or Azurite, Mailpit, ClamAV.

---

## 4. Provisioning order

1. Landing-zone fit check and inventory (ADR-004 gates 1–2) → subscriptions/RGs, tags, budgets, policies.
2. Network: VNet/subnets, NAT, private DNS zones, peering to the hub.
3. Key Vault, managed identities, ACR.
4. PostgreSQL Flexible Server (HA, PgBouncer, extensions, **geo-backup decision**), Azure Managed Redis, Storage.
5. AKS (Standard tier, 1.36, Workload ID, Key Vault CSI add-on, managed Prometheus, Container Insights, Defender).
6. Application Gateway for Containers + ALB Controller; Front Door Premium + WAF; DNS.
7. GitOps bootstrap: Argo CD → Kyverno → OTel Collector → ClamAV → Hydra.
8. Platform workloads; migration runner (control_plane → platform → tenant).
9. Load test with 25 tenants → right-size SKUs → record the final budget (ADR-004 gates 5–7).

---

## 5. Open items that affect setup

| Item | Needed before | Default if undecided |
|---|---|---|
| Reuse existing AKS vs dedicated cluster | Step 5 | Dedicated cluster |
| Geo-redundant backup on prod PostgreSQL | Step 4 (creation-time only) | **Enable** |
| Key Vault Standard vs Premium (HSM per-tenant keys) | Step 3 | Premium in prod |
| Application Gateway for Containers vs AKS app-routing Gateway API | Step 6 | AGC |
| Hydra dev login path (no password grant in OSS) | Identity work | Auth code + PKCE against local Hydra |
| Azure region | Step 1 | Region of the existing .NET estate |
