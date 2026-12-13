# Final ADR Decision Pack — 001–010
**Project:** Canonical Python / PostgreSQL / React Platform  
**Decision review:** 18 November 2026  
**Status:** ADR-001–010 Approved. ADR-004 approves Azure as the strategic cloud; exact SKUs, topology and budget remain implementation gates (§7).  
**Revision:** v2 — 18 November 2026 (review fixes: status consistency, duplicate rules removed, cost arithmetic, Azure bindings, ADR crosswalk)

## Decision summary

| ADR | Topic | Final decision | Status |
|---|---|---|---|
| 001 | Application/backend architecture | Python modular monolith; deployable processes are Api, Bff, ContinuousWorker, Scheduler, WorkflowWorker, and optional Intelligence worker. New business capabilities are modules, not microservices by default. | Approved |
| 002 | Tenancy | Database-per-tenant. Shared control plane holds tenant registry, routing, placement, schema-version and database-reference metadata only. No shared-table/RLS tenancy for v1. | Approved |
| 003 | Identity | Ory Hydra and platform-owned login experience. Authorization Code + PKCE for people; MFA/passkeys; BFF cookie sessions for browser applications; secure native token storage and DPoP for mobile. | Approved |
| 004 | Cloud provider and hosting | Azure strategic cloud; hybrid reuse of suitable existing foundations with isolated new-platform compute/data resources. Existing .NET/MySQL continues. Exact SKUs and budget remain implementation gates. | **Approved direction** |
| 005 | Messaging and background work | PostgreSQL transactional outbox/inbox, PostgreSQL-backed job store, Taskiq execution and SQL-leased workflows first. RabbitMQ is optional; add only when independent consumers, fan-out, routing/back-pressure, or operational decoupling justify it. Valkey remains the cache/realtime substrate. | Approved |
| 006 | PHI, transcripts and AI | Transcripts may be retained only as explicitly classified and encrypted tenant data with access, audit, retention and deletion controls. AI calls go through the governed gateway and approved vendor routes. Transcript retention does not authorize PHI disclosure to a model: each PHI-bearing AI use case needs explicit policy/legal/vendor approval and technical controls. Sensitive content is excluded from logs, traces, metrics, cache keys, message/job payloads, audit detail and error bodies. | Approved |
| 007 | Database migrations | Forward-only production migrations, expand/contract compatibility, reviewed DDL, upgrade-from-previous tests, tenant-fleet rollout controls and tested PITR/restore. Downgrade scripts are not the production rollback strategy. | Approved |
| 008 | Frontend applications | Four independently deployable applications: Marketing Web, Admin Portal, Main Application, Mobile App (React Native/Expo). Shared packages for design system, auth, API contracts and permission UX. Separate admin/main authorization boundaries. Four apps do not require four backend services or clusters. | Approved — revised |
| 009 | Engineering toolchain | Python 3.14, Ruff, mypy strict/ratchet, pytest, import-linter, Orval-generated TypeScript clients from OpenAPI, OpenTelemetry. CI provider is an organization-level choice independent of cloud-provider selection. | Approved |
| 011 | Object storage | Native Azure Blob adapter behind `ObjectStore`; S3 adapter kept for MinIO/AWS portability. | Accepted |
| 012 | Email | `EmailService` resolves the provider dynamically per tenant through `EmailSender` integrations: Microsoft Graph first; Google and plain SMTP as phases require. | Accepted (detail evolves) |
| 013 | Cache | Azure Managed Redis in production; Valkey for local/CI; core-command compatibility rule; Valkey on AKS as exit path. | Accepted |
| 010 | Vendor and BAA governance | Maintain vendor/service eligibility, BAA, data-flow and configuration register. No PHI to a vendor until eligibility, required BAA, configuration, access, retention and incident obligations are verified. | Approved |

---

## ADR-004 — Azure strategic cloud and hybrid infrastructure

### 1. Decision

**Approved direction: Microsoft Azure is the strategic cloud for the platform.**

The existing .NET application remains in operation on Azure. The new Python platform will be introduced alongside it using a hybrid infrastructure strategy:
- Reuse existing Azure governance, landing-zone controls, networking, identity integration, key management, monitoring, registry, and security services where the existing implementation is suitable and has sufficient capacity.
- Keep the new platform's PostgreSQL databases, tenant data, application workloads, secrets, and service identities isolated from the existing application according to environment and tenant boundaries.
- Reuse existing AKS only if AKS is already part of the mixed hosting estate and has sufficient capacity, network/security fit, and operational ownership. Otherwise deploy a dedicated AKS cluster for the new platform.
- Do not migrate the existing .NET application or its MySQL database as part of this decision.
- Keep provider-portable application contracts and OpenTofu modules. AWS remains a documented future portability target, not a second production deployment to fund now.

**Approval boundary:** Azure as strategic cloud is approved. Exact Azure SKUs, resource quantities, deployment topology, and final monthly bill remain subject to inventory, capacity review, calculator validation, and load testing.

### 2. Fixed assumptions

| Dimension | Assumption |
|---|---|
| Existing application | .NET application remains running and maintained |
| Existing hosting | Mixed Azure hosting; exact services and spare capacity not yet inventoried |
| Existing database | Azure-hosted MySQL; existing workload and cost remain in the baseline |
| New platform | Python 3.14, FastAPI, PostgreSQL 18 + pgvector, React/TypeScript, React Native/Expo |
| Production tenants | 25 |
| Region | Existing Azure region to be confirmed; East US is used for illustrative public list-price references only |
| Environments | Separate staging and production deployment/data boundaries |
| Production availability | HA; staging uses lower-cost non-HA resources unless a compliance or test requirement calls for HA |
| Tenancy | Database-per-tenant on the new PostgreSQL platform |
| Messaging | PostgreSQL transactional outbox/jobs first; RabbitMQ excluded from base cost |
| Strategy | Hybrid: reuse suitable shared foundations, isolate new application/data plane where required |
| Billing basis | USD, 730-hour month, public list-price planning estimates; excludes taxes, negotiated discounts and existing baseline costs |

### 3. Target hybrid deployment

| Layer | Existing estate | New platform approach |
|---|---|---|
| Azure subscription / landing zone | Reuse governance and policy if appropriate | New resource groups/tags/budgets; separate production and staging scopes |
| Network | Reuse VNet, DNS, firewall and private connectivity where suitable | Dedicated subnets/private endpoints and network policies for new platform |
| Hosting | Keep existing .NET workloads on current mixed hosting | Deploy Python API/BFF/workers as containers; use existing AKS only after capacity/security review, otherwise dedicated AKS |
| Database | Keep existing MySQL and .NET data model unchanged | New Azure Database for PostgreSQL Flexible Server 18; production zone-redundant HA; staging isolated. Use the built-in PgBouncer (1.25.x, transaction mode) and set `pgbouncer.max_prepared_statements` explicitly in IaC (documented default is 0; 02 §2.2 requires > 0) |
| Cache | Reuse only if existing cache has adequate capacity and tenant/key isolation | Dedicated cache instance per environment: Azure Managed Redis (HA) in production; Valkey for local/CI; core-command compatibility rule — **ADR-013 (Accepted)** |
| Storage | Reuse existing storage account only where security, retention and isolation requirements fit | Azure Blob Storage behind the platform `ObjectStore` port (native Azure Blob adapter — **ADR-011, Accepted**); separate containers/accounts, private endpoint, customer-managed key, versioning, lifecycle and immutability policy as required |
| Email | Existing .NET email route is not assumed reusable | Provider resolved per tenant by `EmailService` through integrations (Microsoft Graph first; Google, plain SMTP later) — **ADR-012 (Accepted)**; ADR-010 entry per provider |
| Identity | Reuse Entra ID for workforce/cloud governance integration | Preserve approved Ory Hydra application identity architecture; do not equate workforce identity with tenant application identity. Ory Hydra runs as an HA deployment on the platform AKS capacity; its database is a separate database on the production PostgreSQL server (control-plane tier), never in a tenant database. Internal staff using `admin-web` should federate to Entra ID through the platform login app (see §10) |
| Secrets and keys | Reuse Key Vault foundation if access and key boundaries can be enforced | Separate vaults or access boundaries for stage/prod; tenant key design follows data-protection ADRs |
| Observability | Reuse Azure Monitor / Log Analytics / App Insights foundations | Add OTel instrumentation and incremental log/metric ingestion budgets; prevent PHI in telemetry |
| Registry / delivery | Reuse ACR and existing pipeline services if suitable | Separate image repositories/permissions and release environments |
| Security/compliance | Reuse existing controls and evidence where applicable | Revalidate every new service, data flow, BAA scope, configuration and operational control |

### 4. Incremental Azure cost model

This model estimates only the **additional monthly spend attributable to the new Python platform**. It does not re-price the existing .NET application, existing MySQL service, existing shared Azure landing zone, or security/compliance services already being paid for.

The estimate assumes that suitable shared services (network foundation, DNS, firewall, identity governance, Key Vault foundation, monitoring workspace, container registry, and delivery tooling) are reused. Only incremental consumption and any additional capacity are counted.

#### 4.1 Production — incremental estimate

| Cost component | Monthly low | Monthly high | Basis |
|---|---:|---:|---|
| Python API/BFF/worker compute capacity | $350 | $850 | Incremental AKS node capacity or equivalent approved container capacity; depends on spare capacity in existing mixed hosting |
| PostgreSQL 18 zone-redundant HA compute | $520 | $520 | Illustrative D4ds v5 4-vCore primary plus equivalent standby |
| PostgreSQL storage / IOPS / backup overage | $160 | $240 | Approx. 512 GiB provisioned on primary and standby, plus performance/backup headroom |
| Managed Redis HA | $105 | $251 | Small HA cache allowance. B5 6-GB two-node is $251.12/month (cited §5). B3 3-GB two-node at ~$105/month is **not yet evidenced in §5 — confirm in the Pricing Calculator**; B1 1-GB two-node ($51.10) is the floor if the load test shows a small working set |
| Blob storage and operations | $25 | $75 | Approx. 1 TiB hot data plus request/retention allowance; redundancy tier affects final price |
| Incremental private networking / ingress / egress | $75 | $250 | Private endpoints, additional traffic, WAF/ingress usage and NAT processing; shared foundation excluded |
| Incremental monitoring/log ingestion | $50 | $175 | OTel/App Insights/Log Analytics incremental ingestion and retention |
| Incremental Key Vault / key operations | $5 | $25 | Existing vault foundation assumed; incremental operations and any added boundary only. **Re-check if per-tenant keys (crypto-shredding, doc 19) are HSM-backed:** HSM keys bill per key per month (plus versions), so 25+ tenant keys can exceed this line |
| **Production incremental total** | **$1,290** | **$2,386** | Before optional dedicated AKS control-plane fee |

#### 4.1a What the production compute line must carry

The $350–$850 compute range must hold every workload below. With zone-redundant node pools (minimum three nodes across zones) the low end is tight; the load test (gate 5) sets the final node size and count.

| Workload | Kind | Minimum production replicas | Notes |
|---|---|---:|---|
| Api | Deployment | 2 (one per zone min.) | Gunicorn + Uvicorn workers |
| Bff | Deployment | 2 | Browser cookie session edge |
| ContinuousWorker | Deployment | 1–2 | Outbox dispatch / inbox; tenant-slot assignment |
| Scheduler | Deployment | 1 (lease-protected) | Second replica only with leasing (03 §7 risk 2) |
| WorkflowWorker | Deployment | 1–2 | SQL-leased instances |
| Intelligence worker | Deployment (optional) | 0–1 | OCR/ML; size separately if enabled — CPU/memory heavy |
| Ory Hydra + platform login app | Deployment | 2 + 2 | HA; own database on the PG server |
| ClamAV | Sidecar or shared service | 1 | Signature DB memory ~1–2 GiB |
| OpenTelemetry collector | DaemonSet or Deployment | per node / 2 | Redaction denylist runs here too |
| Argo CD or Flux, Kyverno | Platform add-ons | per vendor guidance | Skip if already present on a reused cluster |
| Ingress controller / App Gateway for Containers | Platform | 2 | WAF cost sits in the networking line |

#### 4.2 Staging — incremental estimate

| Cost component | Monthly low | Monthly high | Basis |
|---|---:|---:|---|
| Python staging compute | $100 | $250 | Small staging node capacity or equivalent container capacity |
| PostgreSQL staging compute | $130 | $130 | Illustrative D2ds v5 2-vCore single-zone server |
| PostgreSQL staging storage / backup | $30 | $60 | Approx. 256 GiB provisioned plus backup allowance |
| Staging cache | $26 | $51 | One-node small cache at low end; two-node HA if staging test needs it |
| Blob storage and operations | $5 | $20 | Approx. 200 GiB staging allowance |
| Incremental networking / ingress | $25 | $75 | Private endpoint and staging traffic allowance |
| Incremental monitoring/log ingestion | $20 | $75 | Lower staging volume; retention policy should be shorter than production where permitted |
| Incremental Key Vault / key operations | $3 | $15 | Incremental operations / isolated stage vault allowance |
| **Staging incremental total** | **$339** | **$676** | Before optional dedicated AKS control-plane fee |

#### 4.3 Combined incremental budget

| Measure | Low | High |
|---|---:|---:|
| Production monthly | $1,290 | $2,386 |
| Staging monthly | $339 | $676 |
| **Combined monthly incremental** | **$1,629** | **$3,062** |
| **Combined annual incremental** | **$19,548** | **$36,744** |

**Recommended initial planning envelope:** budget approximately **$2,400/month ($28,800/year)** for the new platform's incremental Azure infrastructure, with a provisional ceiling of **$3,100/month** until resource inventory and load testing narrow the range.

If a new AKS Standard production cluster must be created rather than reusing an existing suitable cluster, add approximately **$73/month** for its Standard control-plane SLA fee (730 × $0.10/hour). A separate staging AKS Standard cluster would add another approximately $73/month; a Free-tier staging cluster avoids that fee but has no financially backed control-plane SLA. Node compute is already represented in the compute line and must not be counted twice.

#### 4.4 Explicit exclusions

The incremental model excludes:
- Existing .NET application compute, MySQL, current storage, current networking, and current monitoring baseline.
- Existing Azure landing-zone, firewall, identity governance, compliance operations, and support costs that do not increase because of the new platform.
- AI/LLM inference, embeddings, OCR/Document Intelligence, speech, SMS, email, and other usage-priced external services.
- Engineering/DevOps labor, premium support, taxes, negotiated enterprise discounts and reserved-instance/savings-plan effects.
- A second-region disaster-recovery footprint, cross-region replication and active-active operation.
- RabbitMQ, because ADR-005 selects PostgreSQL outbox/jobs as the initial approach.
- One-time migration, onboarding, security assessment, penetration testing and compliance certification costs.

#### 4.5 In-region resilience (what the base budget buys without a DR region)

- Zone-redundant HA on PostgreSQL protects against a zone failure with automatic failover.
- Point-in-time restore uses the server's automated backups; set backup retention explicitly (the default is short) and record it alongside the RPO/RTO targets in doc 20.
- **Decision required before go-live:** whether to enable geo-redundant backup storage on the production server. It is a low-cost middle ground between no regional protection and a funded second region; it must be chosen at server creation, so it is a provisioning-time decision, not a later toggle.
- State in doc 20 the RPO/RTO that this in-region design actually provides, and that a region-wide outage is outside the v1 objective until a DR footprint is funded.

### 5. Price evidence and calculation notes

The following are public list-price references and are not a substitute for a subscription-specific Azure Pricing Calculator quote:

- Azure Database for PostgreSQL Flexible Server lists D4ds v5 at $259.88/month and D2ds v5 at $129.94/month in the surfaced pricing table. Zone-redundant HA bills both primary and standby compute and storage. At 512 GiB per replica, the published $0.115/GiB-month storage rate implies approximately $117.76/month for both copies, before additional IOPS or backup overage. <https://azure.microsoft.com/en-us/pricing/details/postgresql/flexible-server/> 
- Azure documents zone-redundant HA as primary and warm standby in separate availability zones with synchronous replication and automatic failover. <https://learn.microsoft.com/en-us/azure/postgresql/overview> 
- Azure Managed Redis pricing lists Balanced B5 (6 GB) two-node HA at $251.12/month and B1 (1 GB) two-node HA at $51.10/month. A one-node non-HA B1 is $25.55/month; use non-HA only for staging/test where acceptable. <https://azure.microsoft.com/en-us/pricing/details/managed-redis/> 
- Azure Blob Storage sample pricing lists Hot LRS at $0.0208/GB-month for the first 50 TB; actual redundancy, transactions, retrieval and data transfer change the total. <https://learn.microsoft.com/en-us/azure/storage/blobs/blob-storage-estimate-costs> 
- PostgreSQL 18 is generally available on Azure Database for PostgreSQL Flexible Server (GA announced November 2025, with in-place major-version upgrade). <https://learn.microsoft.com/azure/postgresql/flexible-server/concepts-supported-versions>
- Built-in PgBouncer on Flexible Server is version 1.25.x, runs on the database VM on port 6432, and is supported on General Purpose and Memory Optimized tiers. `pgbouncer.max_prepared_statements` defaults to 0 in the parameter reference and must be set explicitly. <https://learn.microsoft.com/azure/postgresql/connectivity/concepts-pgbouncer>
- AKS production workloads requiring an SLA should use Standard or Automatic rather than Free. AKS Standard control-plane fee is commonly $0.10 per cluster-hour; node compute is separately billed. <https://azure.microsoft.com/en-us/pricing/details/kubernetes-service/> 
- Azure Monitor costs depend primarily on data ingestion and retention; the incremental model must be refined using actual GB/day rather than a fixed per-resource guess. <https://learn.microsoft.com/en-us/azure/azure-monitor/cost-usage> 

### 6. Cost sensitivity and reuse rules

The cost range is intentionally conditional because “mixed hosting” does not establish that an existing AKS cluster is available or has safe capacity.

1. **If existing AKS has capacity:** deploy the new platform into a separately governed namespace/node pool, apply network policies, resource quotas, workload identity, separate secrets and separate production/staging boundaries. Charge only incremental nodes and services.
2. **If no suitable AKS exists:** create a dedicated AKS cluster for the new platform. Add the Standard control-plane fee and the node-pool capacity; do not force the Python platform into an App Service/VM pattern merely to avoid a cluster.
3. **If existing cache/storage/monitoring is reusable:** share the service infrastructure only when separate credentials, private access, tenant boundaries, retention and data classification remain enforceable.
4. **PostgreSQL is a net-new platform dependency:** the existing MySQL cost is not removed or offset. Do not dual-write or migrate the existing .NET application database under this ADR.
5. **Staging data:** prefer synthetic or de-identified data. If staging processes PHI, it must receive the same applicable controls, approvals and contractual coverage as production; lower availability does not mean lower security.

### 7. Approval and implementation gates

Before provisioning:
1. Inventory current Azure subscriptions, regions, resource groups, AKS clusters, App Service plans, VM scale sets, VNets/subnets, NAT/firewall, Key Vault, ACR, Log Analytics workspaces, storage accounts, caches and MySQL SKUs.
2. Identify which shared resources have spare capacity and whether their current network, access, retention and compliance boundaries permit reuse.
3. PostgreSQL 18 is GA on Flexible Server; confirm the pgvector extension version and zone-redundant HA availability in the selected region, enable the built-in PgBouncer, and set `pgbouncer.max_prepared_statements` > 0 in IaC.
4. Run the Azure Pricing Calculator for the selected SKUs and actual storage/IOPS/backup/retention/traffic.
5. Load test the 25-tenant production envelope and record API p95/p99, DB CPU/IOPS/connections, PgBouncer pool wait, cache working set, worker throughput and log GB/day.
6. Validate BAA scope, service eligibility, data-flow diagrams, PHI handling, key ownership, backup/restore, incident response and evidence requirements for every new service.
7. Record the actual shared-versus-dedicated resource decision and the final approved budget.
8. ADR-011–013 are accepted. Before go-live: pick the Managed Redis SKU from the load test (ADR-013).
9. Decide geo-redundant backup storage (§4.5) before the production server is created.

### 8. Options considered

| Option | Summary | Outcome |
|---|---|---|
| A. Azure strategic cloud, hybrid reuse (**chosen**) | New platform on Azure beside the existing .NET/MySQL estate; reuse suitable foundations, isolate the new compute and PostgreSQL data plane | Chosen: the organisation already operates Azure governance, network, identity and monitoring; reuse avoids a second cloud operating model |
| B. AWS for the new platform | Like-for-like production-HA design (EKS, RDS for PostgreSQL, ElastiCache, S3) priced during the earlier comparison | Not chosen: a second cloud to govern, secure, audit and staff while the existing app stays on Azure; no offsetting saving at 25 tenants. Retained as a portability mapping only |
| C. Render (or similar PaaS) + AWS split | Earlier proposal | Superseded: splits production dependencies across providers, weak fit for private networking, BAA scope and database-per-tenant fleet control |
| D. Azure Container Apps instead of AKS | Managed container platform without cluster operations | Not chosen for v1: the delivery design depends on Kubernetes primitives — Kustomize overlays, Argo CD/Flux GitOps, Kyverno admission with cosign/SLSA verification, namespaces/network policies per environment. Revisit if cluster operations become the bottleneck and those controls have Container Apps equivalents |

### 9. Consequences

- **Easier:** one cloud control plane, existing Azure policy/landing-zone/identity governance, existing BAA relationship with Microsoft, a single billing and support channel.
- **Harder:** portable contracts that were written against S3/SES/Valkey assumptions need Azure adapters (ADR-011–013); the new platform must not leak into the existing app's network, vaults or monitoring scopes when reusing them.
- **Revisit:** shared-versus-dedicated AKS after the inventory; geo-redundant backup and DR footprint when an RTO for region loss is set; Container Apps if cluster operations cost exceeds its benefit.

### 10. Coexistence with the existing .NET application

- **v1 default: no runtime integration.** The new platform does not read or write the .NET application's MySQL database, does not share its sessions, and does not call its internal APIs. Any exception requires a named integration point recorded as an ADR (PD-7 covers migration of the existing app and stays Proposed).
- **Shared customers/tenants:** if a business customer exists in both systems, the mapping is an explicit, audited record in the new platform's control plane — not a shared table or cross-database join.
- **Staff identity:** internal staff using `admin-web` (super-admin, support) sign in through the platform login app federated to Entra ID (OIDC), so joiner/mover/leaver and MFA policy stay in Entra. Tenant users keep tenant-bound platform identities under ADR-003. Workforce identity never grants tenant-data access by itself; it maps to platform roles through the same RBAC catalog.

**Decision:** Azure is the strategic cloud. Hybrid reuse is approved as the deployment strategy. Exact resource topology and cost remain implementation gates; existing .NET and MySQL workloads continue unchanged.

---

## Cross-document reconciliation rules

1. `01-platform-architecture.md` is the portable platform policy.
2. `02-tech-stack-python-postgres-react.md` binds that policy to Python/PostgreSQL/React technology.
3. `03-repository-structure.md` defines repository layout only; it cannot override tenancy, host, messaging, frontend, or security policy.
4. `04-technical-architecture.html` is the presentation/technical overview and must mirror the three documents above.
5. Azure is the strategic cloud; use provider-specific Azure deployment overlays. AWS is retained as a portability mapping, not a parallel deployment target.
6. The earlier Render production dependency, shared DB/RLS tenancy, three-host layout, and single web app are superseded.
7. The four frontend applications are Marketing Web, Admin Portal, Main Application, and Mobile App.
8. RabbitMQ is not a v1 prerequisite. PostgreSQL outbox/jobs are the initial durable work architecture.
9. Existing .NET/MySQL workloads remain in service; the new Python platform receives its own PostgreSQL data plane.
10. ADR-011, 012 and 013 (accepted 18 November 2026) bind the portable contracts to Azure: Azure Blob adapter, per-tenant email integrations via `EmailService` (Graph first), Azure Managed Redis with Valkey as the local/CI baseline. Code still targets the ports only.

---

## ADR numbering crosswalk

Two ADR series exist: the **NextGen blueprint** ADRs (011–017, under `AIDocs/PythonPlatform/Decisions/`) and this **application** decision pack (ADR-001–013). Where both cover the same topic, the application ADR is the binding decision for this repository and the blueprint ADR is its source rationale.

| Application ADR | Topic | Blueprint ADR(s) |
|---|---|---|
| ADR-001 | Modular monolith, host/process boundaries | 014 |
| ADR-002 | Database-per-tenant | 014, 016, 017 |
| ADR-003 | Identity (Ory Hydra, PKCE, BFF, DPoP) | 015 |
| ADR-004 | Azure strategic cloud, hybrid | 017 (single infrastructure v1 scope) |
| ADR-005 | Outbox/jobs first, RabbitMQ optional | — (02 §2.4) |
| ADR-006 | PHI, transcripts and AI | 011, 012 (intelligence); PD-1 |
| ADR-007 | Forward-only migrations | — (doc 22) |
| ADR-008 | Four frontend applications | blueprint UI decisions 002–010 |
| ADR-009 | Engineering toolchain | — (02, doc 06) |
| ADR-010 | Vendor and BAA governance | — (doc 19) |
| ADR-011 (Accepted) | Object storage: native Azure Blob adapter | — |
| ADR-012 (Accepted) | Email: per-tenant provider integrations (Graph / Google / SMTP) | — |
| ADR-013 (Accepted) | Cache: Azure Managed Redis in production; Valkey local/CI | Refines blueprint Valkey choice |

> Note: the blueprint ADRs 011–013 and the application ADR-011–013 are different documents. Always cite application ADRs with the `ADR-` prefix and blueprint ADRs by bare number with a link.
