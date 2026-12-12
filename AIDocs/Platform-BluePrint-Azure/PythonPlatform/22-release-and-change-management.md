# 22 — Release and change management

**Status: Decided** (2026-11-17).  
Deploy topology: [15](./15-deploy-infra-and-local-dev.md). Fleet migrations: [17 §5](./17-tenant-fleet-data-access.md). Reliability gates: [20 §11](./20-reliability-dr-and-slos.md). Runtime: [21](./21-python-runtime-rules.md).

Shipping to a fleet of tenant databases is different from shipping to one database: at any moment during a release, **application version N and N+1 are both live, and tenant schemas N-1 and N are both live**. Every rule here exists so that combination is boring. Nothing is built yet.

---

## 1. The release unit

| Artifact | Versioned by | Promoted by |
|---|---|---|
| Container image per host | **Image digest** (`sha256:…`), tagged with the git SHA | Digest, never a mutable tag |
| Tenant schema | Alembic revision id | Fleet runner ([17 §5.3](./17-tenant-fleet-data-access.md)) |
| Platform schema | Alembic revision id | Deploy pipeline |
| Control-plane schema | Alembic revision id | Deploy pipeline |
| Configuration | `config_version` = hash of the rendered config bundle | Git → pipeline (§6) |
| Portal bundles | Digest + `/version.json` | Same pipeline |
| Feature state | `feature_definition` rollout state (§5) | Runtime, no deploy |

A release is the tuple **(image digest, schema revision, config_version)**. All three appear in `/version.json`, in telemetry attributes ([20 §3.1](./20-reliability-dr-and-slos.md)), and in the deployment record. "Which version is running" must never require reading a tag.

---

## 2. Expand / contract is a hard rule

Stated once in [17 §5.2](./17-tenant-fleet-data-access.md); this section is the release wiring around it.

> **Deployed application code must run correctly against tenant schema N-1 and N.**

| Release | Migration phase | Application behaviour |
|---|---|---|
| R | **Expand** — add nullable column / table / index, add `NOT VALID` constraint, begin backfill | Writes both old and new shape; reads old |
| R+1 | **Transition** — finish backfill, `VALIDATE`, `SET NOT NULL` | Reads new, still writes both |
| R+2 | **Contract** — drop old column/table/index | Reads and writes new only |

| Rule | Detail |
|---|---|
| Phases are **separate releases** | Expand and Contract in one deploy is the defect this rule exists to prevent. The CI check rejects a revision containing both an additive and a destructive operation |
| Minimum soak | Contract may not ship until **every** tenant is at or past the Expand revision — the fleet runner's `fleet_migration_lag_tenants` gauge must read 0 and stay 0 for the soak period (default **7 days**) |
| Quarantined tenants block Contract | A tenant stuck on N-1 ([17 §5.3](./17-tenant-fleet-data-access.md)) must be fixed or explicitly waived by a named approver before the destructive phase runs. "Most tenants migrated" is not a release criterion |
| Banned operations | `RENAME COLUMN`, `RENAME TABLE`, in-place type changes that rewrite, removing an enum value, narrowing a column, adding `NOT NULL` without a validated constraint ([17 §5.7](./17-tenant-fleet-data-access.md)) |
| Order of deploy vs migrate | **Deploy the application first, migrate second.** The new code tolerates N-1 by contract; the old code does not necessarily tolerate N |
| Reviewer rule | Every migration gets a second reviewer. Migrations touching `audit_entry`, `app_user`, `role_permission`, `user_permission`, or any partitioned table require a **security or data** reviewer specifically ([19 §8.1](./19-data-protection-and-compliance.md)) |
| Lock profile | Every migration PR states its expected lock level and estimated duration on the largest tenant. "I don't know" is a blocker, not a note |
| Timing | `ACCESS EXCLUSIVE` DDL runs in the cluster's maintenance window ([18 §2](./18-tenant-placement-residency-and-cost.md)) and is named in the release plan |

---

## 3. Deploy strategy and drain semantics

### 3.1 Per host

| Host | Strategy | Settings | Why |
|---|---|---|---|
| `api` | **Rolling** (default) | `maxSurge: 25%`, `maxUnavailable: 0`, `minReadySeconds: 15` | Stateless, N-1 tolerant by §2. Zero unavailable keeps capacity during the roll |
| `bff` | Rolling | Same | Cookie sessions are server-validated, not pod-local |
| `continuous_worker` | Rolling, **one pod at a time** | `maxUnavailable: 1`, `maxSurge: 0` | Shard ownership must settle before the next pod goes; surging would double-claim |
| `scheduler` | **Recreate** | Leader election; one active instance | Two schedulers firing the same job is worse than 20 s of no scheduler |
| `workflow_worker` | Rolling, one at a time | Same as `continuous_worker` | Leases must expire or release cleanly |
| `intelligence` | Rolling | `maxSurge: 50%`, `maxUnavailable: 0` | Jobs are retried from the outbox; surge covers model warm-up |
| Portals | Rolling, then CDN invalidate | `/version.json` flipped last | Avoids a client holding a stale index with new chunk names |
| Control-plane / Platform migrations | Pipeline step **before** host rollout | — | Additive by §2 |
| Fleet tenant migration | Separate, after host rollout | [17 §5.3](./17-tenant-fleet-data-access.md) | Hours, not seconds; it is not part of the deploy |

**Blue/green** is an option for `api` and `bff` at a major cutover (a framework upgrade, a pooler change): two full stacks, traffic switched at the ingress, instant switch-back. Cost is double capacity for the window, and the database is shared by both colours — so it still requires §2, and it never covers a schema problem.

**Canary** is an option for `api`: route 5 % of traffic to the new digest for 30 minutes, compare error rate and p95 against the stable set, promote or abort automatically. **Decided default is rolling**, because with §2 in force and the progressive rollout of §5 available for behaviour changes, canary adds pipeline complexity for a narrow extra benefit. Canary becomes the default if two consecutive releases are rolled back for symptoms a 5 % canary would have caught.

### 3.2 Drain on `SIGTERM`

Shared by every host. The sequence matters more than any single timeout.

| # | Step | Budget |
|---|---|---|
| 0 | `preStop`: sleep **5 s** before the process is signalled | 5 s |
| 1 | Readiness flips to **not ready**; `/health/ready` returns 503 so the endpoint is removed | — |
| 2 | Stop accepting new work: HTTP server stops accepting connections; the dispatcher stops claiming outbox rows; the scheduler stops acquiring jobs; the workflow worker stops acquiring leases | immediate |
| 3 | **Release claims and leases** (below) | ≤ 2 s |
| 4 | Finish in-flight work | ≤ **25 s** |
| 5 | Requeue whatever did not finish | ≤ 2 s |
| 6 | Dispose engines, close the broker channel, flush telemetry | ≤ 5 s |
| 7 | Exit 0 | — |
| — | `terminationGracePeriodSeconds` | **60 s** — always greater than the app's own 30 s budget, so Kubernetes never `SIGKILL`s a well-behaved drain |

**Step 0 exists because endpoint removal is eventually consistent.** Without the 5-second pause, the load balancer sends requests to a pod that has already stopped accepting them, and the symptom is a handful of connection resets on every deploy.

| What must be released | How |
|---|---|
| **Outbox claims** | `UPDATE outbox_message SET claimed_by = NULL, claim_expires_at = NULL WHERE claimed_by = :worker_id AND state = 'claimed'` — per tenant the worker had open. Releasing is better than waiting for claim expiry, which would stall those messages for the expiry period |
| **Workflow leases** | `UPDATE workflow_instance SET lease_owner = NULL, lease_expires_at = NULL WHERE lease_owner = :worker_id` for instances not mid-activity; instances mid-activity finish or are cancelled and their lease is released so another worker resumes |
| **Scheduler job leases** | Same shape on `job_trigger` lease columns ([05 §11](./05-data-model-and-schema.md)) |
| **Platform `tenant_work_item`** | Shard assignment released so the remaining workers pick it up |
| **In-flight broker messages** | `nack(requeue=True)` for anything not yet committed. Delivery is at-least-once and handlers are idempotent ([01 §9](./01-platform-architecture.md)), so a requeue is always safe |
| **HTTP requests** | Finish within step 4. A request still running at the deadline is cancelled; the client sees a connection close and retries (safe methods) or gets a 503 |
| **Process-pool tasks** | Cancelled; the job is requeued ([21 §4](./21-python-runtime-rules.md)) |
| **Export streams** | Cancelled; the job's artifact is not marked complete, so a retry regenerates it ([21 §5](./21-python-runtime-rules.md)) |

| Rule | Detail |
|---|---|
| Long activities | Any workflow activity or job step expected to exceed 25 s is **chunked and checkpointed**, so a drain loses at most one chunk. An activity that cannot be interrupted is a design error |
| Idempotency carries the rest | Requeued work may be partially done. Handlers are idempotent and use `inbox_message` / `idempotency_record` ([01 §9](./01-platform-architecture.md)) |
| Verification | `WorkerDrainTimeout` (alert 35 in [20 §4](./20-reliability-dr-and-slos.md)) fires when a pod terminates with claims still held. A deploy that trips it is investigated, not ignored |
| PodDisruptionBudget | `minAvailable: 1` for every worker, `minAvailable: 50%` for `api`/`bff`, so a node drain cannot take the whole role down |
| Test | A drain test in CI: start the worker, give it work, `SIGTERM`, assert claims are released and nothing is dead-lettered |

---

## 4. Rollback policy

### 4.1 Schema: forward-only (Decided)

Restated from [17 §5.5](./17-tenant-fleet-data-access.md). A bad migration is fixed by a new migration. Downgrade scripts are **not** wired to the fleet runner. Data destroyed by a migration is recovered by PITR for the affected tenants, using the named restore point the runner writes before each tenant's migration ([20 §8](./20-reliability-dr-and-slos.md)).

### 4.2 Application: rollback is always available

**Because** §2 guarantees N-1 tolerance, rolling an application back to the previous digest is safe even when migrations have already run across part or all of the fleet. That is the entire payoff of expand/contract, and it is worth stating plainly:

| Situation | Rolling back the app is… |
|---|---|
| Expand migration applied to some or all tenants; app R has a bug | **Safe.** R-1 ignores the new column/table, which is additive by construction |
| Transition migration applied (`NOT NULL` set after backfill) | **Safe**, provided the backfill made the old write path still valid. The Transition PR must assert this explicitly |
| Contract migration applied (old column dropped) | **Not safe.** R-1 reads a column that no longer exists. This is why Contract is a separate release with a soak (§2) — and why the rollback window for a Contract release is "before you run the Contract migration", not after |
| Data written by R in a shape R-1 cannot read | **Not safe.** Any such change must be gated behind a feature flag (§5), so the rollback is a flag flip, not a deploy |

| Rule | Detail |
|---|---|
| Rollback method | Redeploy the previous **image digest**. Pipelines keep the last 10 digests per host, and a rollback is a single pipeline action with no rebuild |
| Target time | **< 10 minutes** from decision to healthy, verified in the release drill |
| Config rollback | Config is versioned separately (§6); rolling back the image does not roll back config. The release record names both, and the rollback action restores the pair |
| Flags first | For a behaviour change, **flip the flag before rolling back the deploy** (§5). It is seconds instead of minutes, and it does not disturb other changes in the same release |
| What a rollback does **not** fix | Schema state, data already written, messages already published, webhooks already delivered. The release plan says which of these a given release creates |
| Portals | Rollback is a previous digest plus a `/version.json` flip plus a CDN invalidate; alert 37 catches a mismatch ([20 §4](./20-reliability-dr-and-slos.md)) |

---

## 5. Progressive rollout and kill switches

Behaviour changes ride feature flags, not deploys. Flags live in `feature_definition` / `feature_value` ([05 §7](./05-data-model-and-schema.md)) — they are **not** RBAC ([09 §7](./09-security-and-rbac.md)) and never substitute for a permission check.

### 5.1 Catalog columns

Added to `feature_definition`:

| Column | Values |
|---|---|
| `rollout_strategy` | `off` \| `on` \| `percentage` \| `cohort` \| `tenant_list` |
| `rollout_percentage` | `SMALLINT` 0–100 |
| `rollout_subject` | `tenant` \| `user` — what the percentage buckets on |
| `cohort_key` | `tier`, `region`, `plan_code`, or a named cohort |
| `tenant_allow_list` / `tenant_deny_list` | Arrays of tenant keys; deny wins |
| `is_kill_switch` | `BOOLEAN` — marks an operational switch rather than a product flag |
| `owner`, `created_at`, `expires_at` | Lifecycle (§5.4) |

Fleet-wide operational switches live in a control-plane `platform_flag` table with the same shape, so an incident response does not need to touch 1 000 tenant databases.

### 5.2 Targeting

```text
bucket = int(sha256(f"{flag_code}:{subject_key}").hexdigest()[:8], 16) % 10_000
enabled = bucket < rollout_percentage * 100
```

| Rule | Detail |
|---|---|
| Sticky | The hash includes the flag code, so a tenant at 10 % for flag A is not correlated with flag B, and raising 10 % → 20 % never **removes** anyone who was already in |
| Evaluation order | `tenant_deny_list` → `is_kill_switch` off → `tenant_allow_list` → cohort → percentage → default |
| Cohorts | `tier = 'trial'` first, then internal tenants, then `standard`, then `large`/`dedicated` last — the inverse of blast radius |
| Recommended ramp | internal → 1 % → 5 % → 25 % → 50 % → 100 %, with a soak at each step long enough to see the relevant SLI move ([20 §2](./20-reliability-dr-and-slos.md)) |
| Client-side | Portals receive resolved flag values; they never evaluate the hash themselves, so server and client can never disagree ([13](./13-ui-contracts-auth-and-data.md)) |
| Telemetry | Flag state for the evaluated subject is a span attribute, so an A/B difference is visible in traces without a separate pipeline |

### 5.3 Kill switch

| Rule | Value |
|---|---|
| Path | An operator sets `rollout_strategy = 'off'` through the admin API. **No deploy, no migration, no restart** |
| Propagation | ≤ **30 s** fleet-wide: cache TTL 30 s plus a pub/sub invalidation on write, the same mechanism as the registry cache ([16 §6](./16-tenant-lifecycle-and-control-plane.md)) |
| Fail-closed | A flag whose value cannot be read (cache and database both unavailable) evaluates to **off** ([01 §10](./01-platform-architecture.md)). A new feature that cannot be reached is a degradation; one that turns on during an outage is an incident |
| Audited | Every flag change writes to `audit_entry` with before/after, actor, and reason ([19 §8](./19-data-protection-and-compliance.md)) |
| Scope | Kill switches are mandatory for: any new outbound integration, any new background job, anything calling the intelligence worker, and any change to an authentication or authorization path |
| Rehearsal | Every kill switch is exercised at least once in staging before the feature reaches 25 % |

### 5.4 Flag hygiene

| Rule | Detail |
|---|---|
| `expires_at` required | Product flags default to **90 days**. The flag appears on a "stale flags" report at expiry |
| Removal is part of done | A feature at 100 % for two releases has its flag and both code paths removed. A flag left in place is an untested branch |
| Cap | A hard cap on simultaneously active product flags per module (**10**); exceeding it blocks the release pipeline. Combinatorial flag state is a testing problem that grows exponentially |
| Kill switches are exempt from expiry | They are permanent operational controls, but they are reviewed quarterly |
| Debug flags | Per-tenant verbose logging ([20 §3.4](./20-reliability-dr-and-slos.md)) is a flag with a **mandatory** `expires_at` of at most 24 h, enforced at evaluation time, not just by a cleanup job |

---

## 6. Environment promotion and configuration versioning

### 6.1 Configuration is code

```text
deploy/config/
├── base/                  # defaults for every environment
│   ├── api.yaml
│   ├── continuous_worker.yaml
│   └── ...
├── local/
├── staging/
├── production-eu/
└── production-us/         # per region, because clusters and residency differ
```

| Rule | Detail |
|---|---|
| Source of truth | Git. **No console edits.** A change made in a cloud console is reverted by the next drift check, not honoured |
| Secrets | **Never** in these files. Files carry secret-store **references**; the runtime resolves them ([15 §6](./15-deploy-infra-and-local-dev.md), [16 §3](./16-tenant-lifecycle-and-control-plane.md)) |
| Rendering | The pipeline renders `base` + environment overlay into one bundle, hashes it → `config_version`, and stores the bundle as a build artifact |
| Surfacing | `config_version` appears in `/version.json`, in `/health/ready` detail, and as a telemetry attribute ([20 §3.1](./20-reliability-dr-and-slos.md)). "Which config is this pod running" is answerable from a log line |
| Schema | Config is validated against the `pydantic-settings` model **at render time** in CI, not at pod start. A typo fails the pipeline, not the rollout |
| Required-key check | Production overlays must set every key marked production-required (durable broker, durable scheduler, no Dev OpenAPI UI, `verify-full` TLS). Missing one fails the render ([01 §13](./01-platform-architecture.md)) |
| Drift detection | A scheduled job compares live config maps against the rendered bundle; drift is a **P3** and names the key |
| Rollback | Config versions are independently rollback-able; the release record pins the (digest, revision, config_version) tuple (§1) |

### 6.2 Promotion path

| Stage | Gets | Gates to pass before the next stage |
|---|---|---|
| **Local** | Developer Compose ([15 §3](./15-deploy-infra-and-local-dev.md)) | `verify-backend`, `verify-ui` |
| **CI** | Ephemeral, containerized Postgres | Unit, integration, architecture, contract tests; migration up-from-scratch **and** up-from-previous-release |
| **Staging** | Same images, staging config, a **multi-tenant** dataset (10–20 synthetic tenants in v1, including one large one — [017](../Decisions/017-single-infrastructure-v1-scope.md)) | `verify-e2e`, fleet migration dry run, drain test, `asyncio` debug clean ([21 §2](./21-python-runtime-rules.md)), 24 h soak for infrastructure changes |
| **Production (canary region or cohort)** | Same images, production config | SLI comparison over the soak window ([20 §2](./20-reliability-dr-and-slos.md)) |
| **Production (all)** | Same images | — |

| Rule | Detail |
|---|---|
| **The image never changes between stages** | Only config does. A rebuild for production invalidates everything staging proved |
| Staging has a real fleet | A single-tenant staging environment cannot catch connection-budget, engine-cache, or fleet-migration problems — the three failure modes most likely to appear first in production ([17](./17-tenant-fleet-data-access.md)) |
| Migration rehearsal | Every tenant-schema migration runs against a **restored copy of the largest production tenant** in staging, timed, before it reaches production. This is where a 40-minute lock is discovered |
| Emergency path | A security fix may skip the staging soak with a named approver, but never the automated gates in §8 |

---

## 7. Supply chain

| Control | Decision |
|---|---|
| **Image signing** | **cosign** keyless signing with OIDC identity from the CI provider. The cluster admission controller verifies the signature **and** the expected CI identity. An unsigned or foreign-signed image is refused at admission, not at review |
| **Provenance** | SLSA build provenance attestation generated by the pipeline and attached to the image; records source repo, commit, builder, and build parameters. Verified at admission alongside the signature |
| **SBOM** | CycloneDX generated per image, attached as an attestation, and retained for the image's support life. This is what makes "are we affected by CVE-X" a query instead of an investigation |
| **Base image** | Pinned by **digest**, not tag. One shared base per language runtime. Distroless or slim; no shells in runtime images where avoidable |
| **Base-image patch SLA** | Critical **7 days**, High **30 days**, Medium **90 days** from vendor fix. A weekly automated job opens the bump PR; the SLA clock is tracked and breaches are reported |
| **Python dependency scanning** | `pip-audit` / OSV against the resolved `uv.lock` on every build **and** on a nightly schedule against the **currently deployed** digests — a dependency becomes vulnerable while you are not building |
| **Container scanning** | Trivy (or equivalent) on every image: OS packages + language packages |
| **Vulnerability policy** | Critical blocks the build; High blocks release to production (allowed to staging); Medium creates a ticket with the SLA above. Exceptions require a named approver, an expiry date, and a documented compensating control — an exception with no expiry is refused by the gate |
| **License allowlist** | Allowed: MIT, BSD-2/3, Apache-2.0, ISC, PSF, MPL-2.0, Unlicense, CC0. Review required: LGPL (dynamic linking only), EPL. **Denied: GPL-2.0/3.0, AGPL-3.0, SSPL, BUSL, and any "no commercial use" or unknown license.** AGPL in a hosted service is a licensing event, not a lint warning |
| **uv lockfile integrity** | `uv.lock` is committed. CI runs `uv sync --frozen` (fails if the lock disagrees with `pyproject.toml`) and `uv lock --check`. Builds **never** resolve dependencies fresh. Hashes are verified on install |
| **UI lockfile** | `pnpm install --frozen-lockfile`, plus the existing supply audit in `verify-ui` ([14](./14-design-system-and-quality.md)) |
| **Dependency additions** | A new direct dependency requires a line in the PR description: why, what it replaces, license, maintenance signal, transitive count |
| **Registry** | One private registry; images are mirrored, not pulled from public registries at deploy time |
| **Secret scanning** | Pre-commit hook plus a CI scan plus a server-side push protection. A committed secret is rotated immediately ([19 §4](./19-data-protection-and-compliance.md)), not just removed from history |
| **Build isolation** | Builds run in ephemeral runners with no production credentials. The deploy identity is separate from the build identity |

### What a failing gate blocks

| Failing gate | Blocks |
|---|---|
| Unsigned image / failed provenance | **Admission.** The pod never starts, in any environment |
| Critical CVE in image or dependency | The build. No artifact is produced |
| High CVE | Promotion to production; staging deploy is allowed so the fix can be tested |
| Denied license | The build |
| `uv.lock` out of sync / `--frozen` failure | The build |
| Missing SBOM or attestation | Promotion to production |
| Secret detected | The push |
| Missing production-required config key | The config render, therefore the deploy |
| Banned migration operation (§2) | The PR |
| mypy / ruff / import-linter regression ([21 §3](./21-python-runtime-rules.md), [21 §8](./21-python-runtime-rules.md)) | The build |
| Connection-budget overrun ([17 §2.1](./17-tenant-fleet-data-access.md)) | The deploy of that overlay |
| Restore drill older than 35 days ([20 §11](./20-reliability-dr-and-slos.md)) | Production release |
| Error budget exhausted ([20 §2](./20-reliability-dr-and-slos.md)) | Feature releases for that host (not fixes) |
| Fleet migration lag > 0 for a Contract phase (§2) | The Contract migration |

---

## 8. Release gates (operational summary)

The scripts are specified in [15 §9](./15-deploy-infra-and-local-dev.md); this is what each one must assert before a production release.

| Gate | Asserts |
|---|---|
| `tools/verify-backend` | ruff (incl. the ASYNC and banned-api rules), mypy at each package's required level, pytest, import-linter |
| `tools/verify-ui` | Frozen lockfile, lint, unit, supply audit, typecheck |
| `tools/verify-release` | Both of the above, plus SBOM, signature, provenance, vulnerability policy, license policy, **restore-drill recency**, **error-budget state**, and the connection-budget calculation |
| `tools/verify-e2e` | Hosts up, health semantics correct (including: a dead tenant database does **not** make `api` unready — [20 §5](./20-reliability-dr-and-slos.md)), login, one grid/form path, a two-tenant isolation walk |
| Migration gate | Up-from-scratch and up-from-previous-release both green; no banned operations; lock profile declared; rehearsal against the largest-tenant copy timed |
| Drain gate | The §3.2 drain test |

**Override rule:** any gate may be overridden only by a named approver with a ticket and an expiry. Overrides are reported monthly. A gate that is overridden routinely is either wrong or is describing a real problem nobody is fixing — both cases get an ADR.

---

## 9. Open items

| Item | Recommended default until decided |
|---|---|
| Canary as the default for `api` | Rolling (§3.1); switch if two consecutive releases are rolled back for canary-detectable symptoms |
| Release cadence | Weekly for application releases, continuous for fixes; fleet migrations batched into the weekly train |
| Who runs fleet migrations | Platform on-call, from the admin surface ([17 §9](./17-tenant-fleet-data-access.md)), during business hours in the target region — never unattended overnight |
| Per-tenant maintenance notifications | In-app banner for `large`/`dedicated`; silent for `standard`/`trial` unless a read-only window is involved ([18 §4.1](./18-tenant-placement-residency-and-cost.md)) |
| Feature-flag platform | In-house `feature_definition` catalog (§5). A third-party flag service would add an availability dependency on the request path |

---

## Neighbor

- Deploy topology and verify scripts: [15](./15-deploy-infra-and-local-dev.md)
- Fleet migration mechanics: [17](./17-tenant-fleet-data-access.md)
- SLOs, probes, restore drills: [20](./20-reliability-dr-and-slos.md)
- Runtime and typing gates: [21](./21-python-runtime-rules.md)
