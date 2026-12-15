# 10 — Base capability matrix (Must / Should / Good)

**Status: Decided** as the Python base target checklist (2026-11-17).  
Derived from [enterprise-platform-readiness.md](../Architecture/enterprise-platform-readiness.md) and [enterprise-application-features.md](../Architecture/enterprise-application-features.md), rewritten for the Python-of-record platform.  
Parity mapping (historical): [04](./04-capability-parity-inventory.md).

**Launch rule:** all **Must** rows are `Observed` with evidence before “Python base launched” ([06 §6](./06-improvements-and-launch-readiness.md)).

## How to read the columns

| Column | Vocabulary |
|---|---|
| **Pri** | Delivery priority for the base: `Must` · `Should` · `Good`. This is a plan, not a state |
| **Status** | The four house status words: `Observed` (built and verified in this repo) · `Decided` (agreed, not built) · `Open` (shape or priority unsettled) · `Application-specific` (the adopting product owns it) |
| **Evidence** | Where the claim can be checked: test name, module path, or runbook. A `Observed` row without evidence does not count |

Every Status and Evidence cell is empty today — **nothing in this blueprint is implemented yet**. Fill a row only when the evidence exists.

---

## 1. Platform infrastructure

| Capability | Pri | Status | Evidence |
|---|---|---|---|
| Modular hosts + DI composition + SoC | Must | | |
| Database-per-tenant Postgres + provision | Must | | |
| Repository façade + UoW + concurrency 409 | Must | | |
| Soft delete opt-in + partial unique indexes | Must | | |
| Alembic Tenant/Platform migrations | Must | | |
| Fleet migration + definition sync runner (not host start) | Must | | |
| Tenant resolution + TenantContext/CurrentUser | Must | | |
| Authorization Code + PKCE default; ROPC dev-only behind a setting | Must | | |
| OIDC refresh rotation with reuse detection | Must | | |
| RBAC `auth_feature` / `auth_functionality` + access levels | Must | | |
| Record authorization after load | Must | | |
| Permission snapshot ≤30 s staleness, fail-closed | Must | | |
| Settings / feature flags / reference data + sync | Must | | |
| Transactional outbox + inbox + idempotency | Must | | |
| Monthly partitioning + `DETACH` retention on hot append tables | Must | | |
| RabbitMQ (or configured) durable transport | Must | | |
| Durable scheduler (platform Postgres job store) + job handlers | Must | | |
| SQL-leased workflow runtime + durable timers | Must | | |
| Per-tenant fairness (batch cap + round robin) and backpressure in the single dispatcher | Must | | |
| Fleet worker partitioning (claims table) | Deferred — [017 D3](../Decisions/017-single-infrastructure-v1-scope.md) trigger | | |
| Single-cluster v1 topology with `tenant_cluster` row + `cluster_id` ([017](../Decisions/017-single-infrastructure-v1-scope.md)) | Must | | |
| Hybrid/L1+L2 cache with tenant keys | Must | | |
| Object storage with tenant key rules | Must | | |
| Audit writer (append-only, hash-chained) | Must | | |
| Validation pipeline + ApiResponse statuses (400 for validation) | Must | | |
| OpenAPI + Dev-only explorer + `x-required-permission` emission | Must | | |
| Health live/ready (control plane + Platform DB + broker only) | Must | | |
| Per-tenant circuit breaker on tenant DB failure | Must | | |
| **Rate limiting (per-tenant request rate + concurrency)** | **Must** | | |
| Tenant resource governance (DB connection caps, batch share, 429 + `Retry-After`) | Must | | |
| Outbound HTTP egress guard (SSRF-safe) | Must | | |
| OpenTelemetry + redaction | Must | | |
| Production refuse in-memory bus/scheduler | Must | | |
| Architecture dependency tests | Must | | |
| Dead-letter admin + replay API | Should | | |
| Dead-letter admin UI (admin-web) | Should | | |
| External API access: API keys (hashed, prefix-identifiable, scoped, per-key limit, rotation) | Should | | |
| Public / partner API surface (versioned, documented, key-authenticated) | Should | | |
| API gateway / WAF in front of the public surface | Should | | |
| Read replica adapter | Should | | |
| Cluster-wide rate limit | Good | | |
| GraphQL / API marketplace | Good | | |

---

## 2. Identity and account

| Capability | Pri | Status | Evidence |
|---|---|---|---|
| Login / logout / refresh | Must | | |
| Users & roles admin | Must | | |
| Permission matrix admin (features/functionalities/grants) | Must | | |
| User profile + change password | Must | | |
| Forgot / reset / verify email / invite | Must | | |
| Lockout + session revoke hardening | Must | | |
| MFA TOTP | Must | | |
| MFA WebAuthn/passkeys | Must | | |
| Step-up via `acr_values` on the auth-code flow | Must | | |
| Login/security history | Must | | |
| **BFF cookie session for web portals** | **Must** | | |
| Service account / API key admin UX | Should | | |
| **Support impersonation** | **Should** | | |
| External IdP OIDC JIT | Should | | |
| SCIM 2.0 | Should | | |
| SAML SSO | Should | | |
| Device session UX | Should | | |
| Passwordless / adaptive | Good | | |

### Support impersonation controls (all required when the capability ships)

| Control | Rule |
|---|---|
| Separate functionality code | Impersonation is its own `auth_functionality`, never implied by user-admin rights |
| Authorization to start | Time-boxed approval ([Approvals](#5-reporting-approvals-entitlements-webhooks-metering)) **or** recorded tenant consent — never a support engineer acting alone |
| Hard session TTL | The impersonated session expires on a short absolute timer and cannot be refreshed into a longer one |
| Read-only default | Write access requires a second, separately granted level and is off unless explicitly requested |
| Persistent banner | The portal shows an unmissable banner naming both identities for the whole session |
| Dual-subject audit | Every action writes `actor_user_id` **and** `impersonator_user_id` ([05a §6](./05a-module-table-contracts.md)) |
| Prohibited surfaces | Impersonation is refused on credential, MFA enrolment, API-key, and secret-reveal endpoints. There is no path to inherit a customer's credentials |

---

## 3. Communication and notifications

| Capability | Pri | Status | Evidence |
|---|---|---|---|
| Email send + templates + delivery records | Must | | |
| SMS gateway integration | Must | | |
| Outbox-backed send/retry | Must | | |
| In-app notifications + prefs + API | Must | | |
| Realtime soft-ping + poll fallback | Must | | |
| OTP send without storing codes | Must | | |
| Suppression list | Must | | |
| Per-tenant sending domain with SPF, DKIM, and DMARC verification | Must | | |
| Bounce and complaint ingestion feeding the suppression list | Must | | |
| Provider send-rate limits respected (per-tenant throttle, no burst dumping) | Should | | |
| `List-Unsubscribe` header + one-click unsubscribe landing | Should | | |
| Push notifications | Should | | |
| Quiet hours / digests | Should | | |
| WhatsApp / campaigns | Good | | |

**Email deliverability rule:** a tenant sends from a verified domain it owns, not from a shared platform domain. An unverified domain cannot send. Bounces and complaints write a suppression row **before** the next attempt to that address, and a suppressed address is skipped with a recorded reason rather than retried.

---

## 4. Documents, search, intelligence

| Capability | Pri | Status | Evidence |
|---|---|---|---|
| Document metadata + upload/download + ACL | Must | | |
| Malware scan + quarantine state machine | Must | | |
| OCR job orchestration + durable job rows | Must | | |
| Intelligence worker (OCR/classify/barcode/extract) metadata-only | Must | | |
| Federated search contract + fan-out API | Must | | |
| Physical search index | Good | | |
| AI lab / accuracy pack | Should | | |

**Quarantine states** (`document_item.scan_status`): `0 pending → 1 clean` on a clean scan; `0 → 2 infected` or `0 → 3 scan-failed` otherwise. Download is permitted only from `1`. `2` and `3` set `quarantined_at`, raise an audit entry, and keep the blob unreachable by any API; `3` is re-scannable, `2` is not. Scanner implementation: [02 §2.5](./02-tech-stack-python-postgres-react.md).

---

## 5. Reporting, approvals, entitlements, webhooks, metering

| Capability | Pri | Status | Evidence |
|---|---|---|---|
| Report export (CSV + rich formats) | Must | | |
| Report schedules / deliveries | Must | | |
| Report viewer / dashboards (base depth) | Must | | |
| Report builder / definitions admin | Should | | |
| Approvals submit/inbox/decide | Must | | |
| Multi-step approvals / SLA | Should | | |
| Tenant entitlements (quotas) + consume | Must | | |
| Configuration admin APIs/UI | Must | | |
| Webhooks signed outbound + inbound | Must | | |
| Webhooks admin retry dashboard | Should | | |
| **Metering: module-declared meter definitions** | **Should** | | |
| **Metering: append-only `usage_event` + `usage_rollup`** | **Should** | | |
| **Metering: idempotent recording** | **Should** | | |
| **Metering: billing-provider export seam** | **Should** | | |

Metering records **what a tenant used**, which is a different question from what a tenant is allowed to use (`tenant_entitlement`). Recording is idempotent on `usage_event.idempotency_key`, so a retried handler cannot double-bill. The export seam publishes rollups; the platform does not integrate a billing provider itself ([03](./03-repository-structure.md), [05a §11](./05a-module-table-contracts.md)).

---

## 6. Audit, privacy, localization, integrations

| Capability | Pri | Status | Evidence |
|---|---|---|---|
| Audit query APIs + admin/main viewers | Must | | |
| Audit retention purge by **partition detach** (not mass delete) | Must | | |
| Tamper-evident audit chain | Must | | |
| **Signed checkpoints + streaming export to a WORM sink** | **Must** | | |
| Privacy export/erase contracts | Must | | |
| Durable legal hold (blocks erase and purge) | Must | | |
| Privacy retention orchestration | Should | | |
| Locale + timezone catalogues + user prefs | Must | | |
| Additional message packs / RTL | Should | | |
| Integration registry + entitlements gate | Must | | |
| Field-level change history module | Should | | |

Partitioned retention applies to `audit_entry`, `outbox_message`, `inbox_message`, `webhook_delivery`, `notification_item`, and `user_session` ([05 §2](./05-data-model-and-schema.md)). A purge that cannot drop a partition because a legal hold covers rows inside it is reported, not silently skipped.

---

## 7. Frontend platform (`ui/`) — see [11](./11-frontend-architecture.md)–[14](./14-design-system-and-quality.md)

| Capability | Pri | Status | Evidence |
|---|---|---|---|
| pnpm workspace + strict TS + lint/test gates | Must | | |
| Design tokens + `ui-web` facades + showcase | Must | | |
| App shell, nav, breadcrumbs, access-denied | Must | | |
| Auth session UX (BFF cookies) + MFA step-up | Must | | |
| **Tenant selection and switching** | **Must** | | |
| Permission route/action gates (generated from `x-required-permission`) | Must | | |
| OpenAPI client + TanStack Query + cache-policy | Must | | |
| Client version header + minimum-supported-version handling | Must | | |
| EnterpriseDataGrid G1–G4 vs API | Must | | |
| Forms kit (RHF + Zod + API 400 field errors + unsaved) | Must | | |
| Feature / route manifests | Must | | |
| `/patterns/*` canonical templates | Must | | |
| main-web reference feature (list/form/detail/dashboard) | Must | | |
| admin-web Users/Roles/RBAC/config entry points | Must | | |
| Notifications bell + realtime/poll fallback | Must | | |
| Tenant branding overlay | Must | | |
| **i18n scaffolding (no hard-coded user-facing strings; `en` catalogue may be the only one shipped)** | **Must** | | |
| **Timezone + Intl/ICU formatting through a shared helper** | **Must** | | |
| Telemetry hooks (no secrets) | Must | | |
| Playwright smoke + Vitest + supply audit | Must | | |
| mobile Expo vertical slice + blocking upgrade screen | Must | | |
| Command palette (⌘K) with navigation + actions ([12 §5](./12-ui-apps-packages-and-patterns.md)) | Must | | |
| Design language spec + five approved hero screens ([14 §1a](./14-design-system-and-quality.md)) | Must | | |
| Tenant brand color → derived, contrast-checked accent ramp | Must | | |
| Visual regression on `/patterns/*` and `/kit` | Must | | |
| Core Web Vitals budgets (INP, LCP, CLS) enforced | Must | | |
| AI interaction patterns (`/patterns/ai-*`) | Should | | |
| Additional locale packs / RTL | Should | | |
| Storybook (optional; showcase primary) | Should | | |
| Configurable drag-drop dashboards | Good | | |
| Micro-frontends | Good | | |

i18n scaffolding is Must because retrofitting string extraction across a shipped portal is far more expensive than wrapping strings from day one — shipping only the `en` catalogue satisfies the rule. Translating into further locales and RTL layout stay Should.

Backend must preserve contracts these surfaces expect, or version deliberately.

---

## 8. Deploy and operations

| Capability | Pri | Status | Evidence |
|---|---|---|---|
| Compose local dependencies (Postgres, RabbitMQ, Valkey) | Must | | |
| IaC (OpenTofu/Terraform) for every environment | Must | | |
| GitOps reconciliation (Argo CD or Flux) + admission policy verifying signatures | Must | | |
| One image per host + health | Must | | |
| Kustomize overlays / OneClickDeploy profiles | Must | | |
| verify-backend + verify-ui + release gate | Must | | |
| E2E smoke | Must | | |
| **Dual-tenant isolation E2E** | **Must** | | |
| **Named load scenarios with pass thresholds** | **Must** | | |
| **Scale test (100 synthetic tenants, one cluster — [017](../Decisions/017-single-infrastructure-v1-scope.md)) as a release gate** | **Must** | | |
| Fleet scale test (1 000 tenants, ≥ 2 clusters) | Deferred — [017 D3](../Decisions/017-single-infrastructure-v1-scope.md) trigger | | |
| **Restore drills as a release gate (drill recency fails `verify-release`)** | **Must** | | |
| **Chaos cases per dependency with expected degraded behaviour** | **Must** | | |
| Seeded test tenants + test data management | Must | | |
| Backup/restore runbook | Must | | |
| Key rotation runbook | Must | | |
| Dead-letter replay runbook | Must | | |
| Multi-region warm standby | Deferred — [017 D3](../Decisions/017-single-infrastructure-v1-scope.md) trigger | | |

Scenario definitions and thresholds: [06 §3](./06-improvements-and-launch-readiness.md). SLOs: [20](./20-reliability-dr-and-slos.md).

---

## 9. Explicit non-goals for base

- Healthcare/DME domain entities  
- Replacing React with another UI stack  
- Exact clone of every .NET type name  
- Enabling a second SoR database engine as required  

---

## Neighbor

- Architecture: [01](./01-platform-architecture.md)  
- Launch: [06](./06-improvements-and-launch-readiness.md)  
- Security: [09](./09-security-and-rbac.md)  
- Reliability: [20](./20-reliability-dr-and-slos.md)
