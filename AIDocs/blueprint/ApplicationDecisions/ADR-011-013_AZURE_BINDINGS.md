# ADR-011 – ADR-013 — Azure bindings for portable contracts

**Status:** ADR-011 Accepted · ADR-012 Accepted (direction; detail evolves by phase) · ADR-013 Accepted  
**Date:** 18 November 2026  
**Deciders:** Project owner; platform architecture; security/compliance (ADR-010 register owner)  
**Supersedes:** `ADR-011-013_AZURE_BINDINGS_PROPOSED.md`

Code still targets the ports (`ObjectStore`, `EmailSender`, cache client). No module imports a storage, mail or cache SDK directly.

---

## ADR-011 — Object storage: native Azure Blob adapter — **Accepted**

**Decision.** Implement `AzureBlobObjectStore` (async `azure-storage-blob`, workload identity) behind `ObjectStore`. Keep the S3-compatible adapter for local MinIO and the AWS portability mapping. Tenant-prefix rule, type/size allow-list and scan-before-download stay in the caller, not the adapter.

**Rejected:** S3-API proxy in front of Blob (extra PHI-handling component to run and assess); S3 on AWS (second cloud in BAA scope, cross-cloud egress).

**Consequences.** One cloud, one identity model, one BAA scope. Two adapters must stay conformant, so a shared adapter contract test suite runs against MinIO and Azurite in CI.

**Action items**
1. [ ] `ObjectStore` contract tests: put/get/delete/presign/list-by-prefix/cross-tenant refusal.
2. [ ] Azure Blob adapter; CI against Azurite.
3. [ ] OpenTofu: storage account, private endpoint, customer-managed key, versioning, lifecycle, soft delete.

---

## ADR-012 — Email: provider resolved per tenant through integrations — **Accepted (direction; detail evolves by phase)**

**Decision.** Email follows the platform module/integration shape:

`Communication module → Email → EmailService → EmailSender port → resolved integration (Microsoft Graph | Google | plain SMTP | …)`

- `EmailService` resolves the integration **dynamically** from the tenant's (or platform's) configured mail provider. Modules never pick or import a provider.
- Each provider is an adapter under `integrations/email/` behind the `EmailSender` port. **Microsoft Graph** is the first; Google and plain SMTP follow as development phases need them.
- Sends run on the outbox/job path with an idempotency key, never inside the HTTP request.

**Guardrails that apply to every provider** (from existing platform rules, not new design):
- Provider credentials and consent live in Key Vault and the integration registry, never in code or payloads.
- Grant the least access the provider allows. For Graph, that means scoping to named mailboxes with Exchange Online RBAC for Applications, not an organisation-wide `Mail.Send` grant.
- Respect provider throttling (for example, Exchange Online's per-mailbox limits) through the job retry path.
- No PHI in bodies by default (ADR-006). Each provider gets an ADR-010 register entry before real data flows.

**Deferred to the development phases:** platform-mailbox versus tenant-mailbox lanes, send-as versus on-behalf-of, bounce handling, the provider-selection rules, and onboarding runbooks.

---

## ADR-013 — Cache: Azure Managed Redis in production, Valkey as the baseline — **Accepted**

### Context — "didn't we decide Valkey?"
Yes. The blueprint chose **Valkey** for two reasons: to avoid self-hosting a source-available Redis build (the "Redis (license policy)" rejection), and to standardise on an open protocol and client. That decision still holds for local, CI and self-hosted use. What changed is the hosting: **Azure has no managed Valkey service**. Microsoft offers managed Redis only, and running Valkey on Azure means operating it yourself on AKS, for which Microsoft publishes a deployment guide. Azure Managed Redis is a Microsoft-operated first-party service built on Redis Enterprise. You consume it; you do not run or distribute Redis code.

### Decision
- **Production:** Azure Managed Redis (HA), sized from the load test (B1 / B3 / B5).
- **Local and CI:** Valkey (unchanged).
- **Compatibility rule:** application code uses only the core command set common to Valkey and Redis: strings, hashes, sorted sets, pub/sub, `INCR`/`EXPIRE`-style rate limiting, Lua only where both engines support it. No Redis Enterprise modules (search, JSON, time series). CI runs against Valkey, staging against Managed Redis, so drift is caught.
- **Exit path:** Valkey on AKS remains the documented fallback if cost, licence position or features change.
- **Licence policy wording:** the non-goal changes from "Redis (license policy)" to "**self-hosted** Redis (license policy)".

### Rejected
- **Self-hosted Valkey on AKS for v1:** replication, failover, persistence and upgrades become the team's on-call responsibility, for a component that sits on the authorization path.
- **Reusing the existing .NET app's cache:** it would share a failure domain with the permission-snapshot cache, which fails closed.

### Consequences
- The "Valkey" label in docs now means "Valkey-compatible protocol", not "Valkey binary in production".
- Fail-closed behaviour on cache loss is load-tested (ADR-004 gate 5).

### Action items
1. [ ] Choose the SKU from the load-test working set.
2. [ ] Add a CI job against Valkey and a staging check against Managed Redis.
3. [ ] Add a lint/architecture rule banning module-specific commands.
