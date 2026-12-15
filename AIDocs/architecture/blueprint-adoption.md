# Platform blueprint: how this repository adopts it

The final platform blueprint (Python · PostgreSQL · React · Azure, approved 18 Nov 2026) is the
target for this repository. Its authority order: application ADR-001–013 > chapter 01 > 02 > 03
> chapters 04–22 > blueprint decisions 001–017. The source package is
`Final-Python-Platform-BluePrint` (kept outside the repo); this folder records what we adopt,
the decisions we had to make where it is silent, and the order of work.

## What changes

| Area | Before (commit 8f3ab8d) | Blueprint |
|---|---|---|
| Tenancy | One shared database, RLS per row | Database per tenant + control-plane DB + platform DB (ADR-002) |
| Data access | Sync SQLAlchemy, psycopg | Async SQLAlchemy 2 + asyncpg, PostgreSQL 18, pgvector |
| Migrations | One Alembic line | Three lines: `database/{control_plane,platform,tenant}`; forward-only, expand/contract (ADR-007) |
| Hosts | api, worker, scheduler (APScheduler) | api, bff, continuous_worker, scheduler, workflow_worker, intelligence (ADR-001) |
| Background work | Outbox + APScheduler | Postgres outbox/inbox, Postgres job store, Taskiq executes, SQL-leased workflows (ADR-005) |
| Identity | Own sessions and passwords | Ory Hydra + platform login app, PKCE, MFA, BFF cookie sessions, staff via Entra (ADR-003) |
| Frontend | One app `frontend/apps/web` | Four apps under `ui/apps`: marketing-web, admin-web, main-web, mobile (ADR-008) |
| Hosting | Render | Azure: AKS, Flexible Server 18 + PgBouncer, Managed Redis, Blob, Key Vault (ADR-004, 011–013) |
| Toolchain | Python 3.12, pyright | Python 3.14, mypy strict ratchet, import-linter, Orval, OpenTelemetry (ADR-009) |

## Order of work

1. **Backend foundation**: three databases, provisioner, migration runner, async persistence,
   tenant resolution, outbox/jobs/hosts, ApiResponse envelope; every existing module moved over.
2. **Identity**: Hydra, login app, BFF, RBAC catalog in tenant DBs, audit chain.
3. **Frontend**: `ui/` with four apps and shared packages.
4. **Deployment**: Dockerfile per host, `deploy/` Kustomize, OpenTofu under
   `infrastructure/providers/azure`, Azure Blob and Managed Redis adapters, CI stages.

Each step ends with all checks and tests passing.

## Status (19 Nov 2026)

| Area | Done | Still to do |
|---|---|---|
| Tenancy | Database per tenant, three migration lines, registry, provisioner, fleet runner, engine cache, breaker, tenant work items; data moved from the old database | Credential rotation job; XID-age monitor |
| Persistence | Python 3.14, PostgreSQL 18; SQLAlchemy async + asyncpg everywhere in product code (D19, D27): stores, use cases, routes, hosts, outbox relay, job store; Ruff ASYNC + banned sync engine/session; vendor calls and Argon2 run in worker threads (D28) | Async vendor clients (httpx.AsyncClient) in the integration adapters, replacing the worker threads |
| Hosts | api, bff, continuous_worker, scheduler, workflow_worker (no flows yet), intelligence (health only), `connect-migrate`; probes on every host | The SQL-leased workflow runtime with the first flow |
| Jobs | Platform job store, leader lock, misfire policy, every run recorded | Taskiq execution when a job must leave the scheduler (D24) |
| Identity | Ory Hydra, platform login step, BFF (PKCE, encrypted sessions, CSRF, refresh, back-channel logout), tokens bound to one tenant; people, credentials, sessions, roles and invitations in tenant databases (D30), sign-in by organization code (D33), pending sign-ups in the control plane (D34), `connect-migrate identity-move`; the API's cookie sign-in removed (D32); staff see people one organization at a time (D31); the tenant permission catalog synced by the fleet runner and checked on every client route of an organization: setup, Sam and billing (D35); per-person grants and denies on the Users page (D36); hash-chained, insert-only audit log in each tenant database, written for people and permission changes (D37); field encryption of the tax id and people's phone numbers with a data key per tenant (D38); two-step sign-in with an authenticator app and recovery codes (D39); passkeys (D40) | An organization setting that requires two-step sign-in or a passkey, step-up for sensitive actions, the Key Vault key wrapper and its role before stage, blind indexes and more sealed fields (lead contacts), keeping each audit head outside the database, staff through Entra federation, mobile sign-in through Hydra (PKCE), drop the control-plane people tables after the move is verified |
| API | Error envelope, validation 400, `x-required-permission` on every `/tenants/{tenant_id}` client route, enforced by a test (D35) | Success bodies in the envelope (D25) |
| Frontend | Four apps under `ui/`, shared packages, BFF sign-in, Azure DevOps look kept | Remaining screens onto TanStack Query; command palette; `/kit`, `/patterns`; dark theme |
| Deployment | Dockerfiles, compose, Kustomize, Argo CD, Kyverno, OpenTofu for Azure, Azure DevOps pipelines, Blob, Redis and Key Vault adapters | Run the ADR-004 §7 gates against the real subscription; first `tofu apply` (base images pinned by digest 18 Nov 2026) |

## Decisions taken where the blueprint is silent or split

| # | Question | Decision | Why |
|---|---|---|---|
| D1 | Module template (README §5 item 5) | `contract.py / domain / application / infrastructure / api / tests` | Final 03 §2; the existing modules already use it |
| D2 | Frontend package names (03 vs 11) | Chapter 11 names: `ui-web`, `design-tokens`, `auth-core`, `api-client`, `api-contracts`, `permissions`, `route-manifest`, `cache-policy`, `forms`, `data-grid`, `telemetry`, `utilities`, `config` | 03 is layout only and cannot override frontend policy |
| D3 | Look and feel | Keep the Azure DevOps style as design tokens + one shared AppShell | Product owner's direction |
| D4 | Website chat history in sessionStorage | Memory only | Blueprint 003 forbids prompts/completions in browser storage |
| D5 | pgvector on the Windows dev machine | Off locally until a feature stores embeddings; on in Azure | No official Windows build |
| D6 | BFF login/callback paths and cookie | `/bff/login`, `/bff/callback`, `/bff/logout`, `/bff/session`, `/bff/backchannel-logout`; cookie `__Host-connect-session` (HttpOnly, Secure, SameSite=Lax); CSRF header `X-Connect-Bff: 1` | Not named in the blueprint |
| D7 | Where the BFF keeps tokens | Encrypted (per-environment key) in a `bff_session` table in the platform DB; the cookie holds only an opaque id | 01 §10 bans tokens in cache; 05a bans them in `user_session` |
| D8 | Staff grants | `platform_staff` / `platform_staff_role` in the control-plane DB, same permission codes and levels as tenants; staff tokens carry `tid=platform` | Not defined in the blueprint |
| D9 | Local sign-in | Real Ory Hydra (Windows binary) on its own local DB; `CONNECT_AUTH_DEV_BYPASS` stays local-only | Hydra is installed locally; the Authlib stub is optional |

| D10 | Taskiq broker (no document names one) | Taskiq with a PostgreSQL-backed broker over the platform DB tables; never Redis as a durable broker | Cache down must stay "degraded", not "work lost" (20 §5.1) |
| D11 | Outbox batch, attempts, backoff (unspecified) | 50 rows per tenant per cycle, round robin; max 8 attempts (existing `CONNECT_OUTBOX_MAX_ATTEMPTS`); backoff 2^n s capped at 15 min, ±20 % jitter; then `dead_letter` | Matches today's outbox setting |
| D12 | `idempotency_record` cannot return the original result | Add `request_hash` and `response_status`, `response_body` (JSONB, ids/codes only) | 16 §3 requires replaying the original result and 409 on a different payload |
| D13 | Type checker | mypy per the ratchet in 21 §8; pyright stays in CI until mypy is green, then is removed | ADR-009 |

| D14 | Tenant key length vs Postgres' 63-character identifiers (C12) | Key `^[a-z][a-z0-9]{2,39}$` (no hyphens, ≤ 40); DB `t_{key}`, roles `t_{key}_app`, `_migrate`, `_worker`, `_ro`, `_audit` | `t_{key}_audit_retention` would be truncated |
| D15 | UNIQUE on partitioned outbox/inbox (C11) | `outbox_message` partitioned, unique `(message_id, created_at)`; `inbox_message` **not** partitioned so `message_id` stays globally unique (the dedupe contract) | Postgres needs the partition key in every unique index |
| D16 | Platform version table (C8) | Each line keeps Alembic's `alembic_version`; no separate `platform_schema_version` | One source of truth |
| D17 | Worker timeouts with no worker role | Add `t_{key}_worker` with the worker timeouts | 17 §3.2 lists them |
| D18 | Who owns the registry | `platform/tenancy` resolves tenants (cache, engine cache, breaker); `modules/tenants` owns registry writes, lifecycle API and provisioner | Not stated |
| D19 | Order of the database move | First database per tenant on the existing synchronous driver (done: `platform/persistence/databases.py`, `tenant_engines.py`, `platform/tenancy/registry.py`, `connect-migrate`); then async (SQLAlchemy async + asyncpg) module by module | Splitting databases and changing the driver at once would leave the product broken for weeks |
| D20 | RLS on the control plane | The control plane keeps the existing policies on the tables that move to tenant databases in the identity step (people, memberships, invitations, billing, staff tables); tenant databases have none | Some control-plane queries rely on the policies to hide other tenants' rows; removing them before those tables move would leak data |
| D21 | Staff alerts | In the control plane, not the platform DB | They are computed from billing and registry data there |
| D23 | Where people live during the sign-in step | Users, credentials and memberships stay in the control plane while Hydra, the login step and the BFF go live; moving them to tenant databases (blueprint 05a §3) is its own step, after the frontend uses the BFF | Moving identity data and changing sign-in at once would leave nobody able to sign in if either step failed |
| D24 | Who executes scheduled jobs | `platform/jobs` owns definitions, triggers, fires, misfire policy and the leader lock; the scheduler process runs the handler itself (as APScheduler did). Taskiq workers execute when a job must leave the scheduler process | The blueprint names no Taskiq broker; a Redis broker would make the cache durable |
| D25 | ApiResponse rollout | Errors move to the envelope first (`{success:false,status,code,message,errors[],correlation_id}`, validation 400); success bodies keep their shape until the new frontend reads the envelope | Changing every success body breaks every client at once |
| D26 | Process manager for api and bff | The images run Gunicorn with `uvicorn_worker.UvicornWorker` (`infrastructure/docker/gunicorn.conf.py`, workers from `CONNECT_HTTP_WORKERS`); local development keeps `connect-api` / `connect-bff` on uvicorn | Gunicorn does not run on the Windows development machines |
| D27 | What stays synchronous after the async move | Alembic migrations, the provisioner's DDL (`Fleet`, run by the worker in a thread on its own engine), `scripts/`, and test set-up; everything a request or a job touches is async. Ruff `TID251` bans `create_engine`, `Session` and `sessionmaker` elsewhere | DDL and Alembic are synchronous libraries and run outside request paths |
| D28 | Vendor SDKs during the async move | The integration ports stay synchronous; use cases call them through `asyncio.to_thread` and read model streams through `iterate_in_thread`. Argon2 hashing runs in a thread too | Converting every adapter and fake at once was not needed to stop blocking the event loop; adapters can move to async clients one at a time |
| D29 | Image signing | cosign with an Azure Key Vault key (`connect-image-signing`, EC P-256, in the prod vault, `azurekms://`); Kyverno and the promotion step verify with its public key (`deploy/policies/image-signing.pub`). The pipeline keeps a `keyless` switch | Public Sigstore's Fulcio is not known to accept the Azure DevOps OIDC issuer; a vault key works today and never leaves the vault |
| D30 | People in several organizations | One account per organization: `app_user` lives in the organization's own database, with its own password. An invitation to a second organization creates a second account there | Blueprint 05a Â§3; no table spans tenant databases (agreed 18 Nov 2026) |
| D31 | Staff views of people and roles | Per organization: staff choose an organization, then see its members and roles, one database at a time | A cross-organization list would open every tenant database (agreed 18 Nov 2026) |
| D32 | The API's own cookie sign-in | Removed with the identity move: browsers sign in through the BFF and Hydra, mobile through Hydra; the API accepts platform tokens only (plus Entra for staff, and the local development headers) | One way in, so the move only has to handle one path (agreed 18 Nov 2026) |
| D33 | How sign-in finds the organization | The organization code people already have (for example `CA-7KQ2M9XA`), resolved in the control-plane registry. Asked for first on the shared domain, remembered in the browser, carried in every email link; a verified custom host replaces it later (blueprint 13 Â§2) | Never search every tenant database by email (blueprint 01 Â§5) (agreed 18 Nov 2026) |
| D34 | A sign-up before its organization has a database | The control plane keeps a `pending_registration` (name, email, password hash, terms, verification token) until the owner verifies; the worker creates the database and then the owner's `app_user`, credential and owner role in it, and removes the pending row | D22 gives an organization a database only after verification, so the owner's account cannot live there yet |
| D35 | Where the tenant permission catalog is defined, and its starting grants | In code (`connect.platform.security.catalog`), copied into each tenant database by the fleet runner after every migration and on every run. Functionalities no longer in code are marked inactive, never deleted. Each system role's defaults are inserted once and match what the role could already do, so turning the checks on changes nobody's access; an organization's later changes are kept. Routes declare `**needs(code, level)`, which adds the check and `x-required-permission` together. Staff are not in the catalog | FastAPI 0.162 includes routers lazily, so the declaration carries its own OpenAPI entry instead of the app walking its routes; on the setup routes (`organization.*`), Sam's routes (`sales_agent.*`) and billing (`billing.*`). `GET /tenants/{id}` alone has no check: any member sees the organization's name and status |
| D36 | Changing one person's permissions | An owner or admin opens a person from the Users page (`/app/users/{id}/permissions`) and, per functionality, keeps the role's level or sets allow read, allow change, or deny on the person (`user_permission`). Deny wins, so an allow where the role itself denies is refused with a reason (change the role instead). Nobody changes their own permissions, and the owner's cannot be changed: an organization always keeps someone with full access | Azure DevOps-style: role level, the person's setting and the result side by side; `granted_by` records who set it |
| D37 | The tenant audit log | `audit_entry` in each tenant database (t_0004). The database assigns `chain_seq`, `prev_hash` and `entry_hash` = sha256(prev_hash || canonical text) in a BEFORE INSERT trigger under an advisory lock, so code cannot write a wrong hash or fork the chain. Triggers refuse UPDATE, DELETE and TRUNCATE for every role; the fleet runner also revokes them from the app roles. `connect-migrate audit-verify` recomputes every hash in Python from the columns, without the database's functions. Detail holds ids and short labels only, never secrets or PHI | A superuser who disables the triggers can rewrite the whole chain; keeping each head (place and hash) outside the database closes that, and is not built yet |
| D38 | Field encryption and its keys | AES-256-GCM, the value bound to its place (`table.column:row`) as additional data; `0x01 | key id | nonce | ciphertext`. Each tenant has its own data keys in `tenant_data_key` (t_0005), stored only wrapped; one is active, retired ones keep opening old values. `CONNECT_FIELD_KEK` names the wrapping key: `secret:<name>` (a 32-byte key in the secret store, local and dev only; local makes its own) or `keyvault:<key url>` (required elsewhere; the key never leaves the vault). Sealed so far: `tenant_profiles.tax_id`, `app_user.phone`; the plaintext columns are emptied on save and by `connect-migrate seal-fields`, then dropped later | Dev keeps its KEK as a Key Vault secret because creating a Key Vault key needs Key Vault Crypto Officer, which the dev access request does not grant; the Key Vault wrapper (azure-keyvault-keys) and that role come before stage. Pending sign-ups in the control plane keep the phone in plaintext until the owner's account is created |
| D39 | Two-step sign-in | TOTP (RFC 6238: SHA-1, 6 digits, 30 s, one step of drift) in `user_mfa_factor` (t_0006), the secret sealed with the tenant's field key (D38); a code is refused once its step has been used. Ten recovery codes, stored as SHA-256 hashes, each once. After a right password the BFF returns a five-minute ticket, signed with the server key and bound to the Hydra login challenge, instead of accepting the login; `POST /bff/hydra/login/mfa` takes the code and accepts with `amr` pwd+otp. Wrong codes are `mfa_failed` auth events, locked like passwords (five in the window). Turning it off or replacing recovery codes needs a current code; turning on, off, replacing codes and using a recovery code are audited (D37). Self-service at `/app/account/security` | Passkeys are D40. Staff use Entra's own MFA |
| D40 | Passkeys | WebAuthn with py_webauthn (Duo Labs, BSD-3-Clause), in the identity infrastructure only. `user_passkey` (t_0007) keeps public keys only; `credential_id` is unique; `sign_count` catches a cloned device that keeps a counter. Relying party: `CONNECT_PASSKEY_RP_ID`, else the login page's host; origins are our `cors_origins` on that domain. Discoverable keys, user verification required both times, no attestation. Added while signed in (`/auth/passkeys`): a one-use challenge in `user_passkey_challenge` (5 min), a current authenticator code when that is on, ten per person, added and removed audited (D37). Signing in (`/bff/hydra/login/passkey`): organization code, then a 5-minute signed ticket carrying the challenge and bound to the Hydra login challenge; the passkey alone signs in, amr `hwk` + `user` (acr mfa). Failures are `passkey_failed` events, throttled per caller address like passwords | Conditional UI (passkeys offered in the email field's autofill), passkey-only accounts with no password, and mobile passkeys come later |
| D41 | Sign in without an organization code | People sign in with only their email and password, or a passkey; the organization code (D33) is optional. Control plane cp_0005: `sign_in_directory` (SHA-256 of the lowercase email, tenant) and `passkey_directory` (SHA-256 of the credential id, tenant), hashes only. Identity code notes a new account or passkey on the tenant session; `Databases.tenant` writes the notes after that session commits, so the directory never names an account that was rolled back. `connect-migrate sign-in-directory` rebuilds it from the tenant databases. The BFF checks the password in every open organization the email maps to; nothing is said about any of them until the password is right. Right in one: signed in there. Right in several: the BFF answers `choose_organization` with their names and the page sends the same password again with the chosen code. Wrong everywhere, or an unknown email (one decoy hash): the same 401. A passkey finds its organization from its credential id. Forgot password without a code sends one reset email per organization | A missing directory row (written after commit, outside its transaction) costs that person a sign-in until the rebuild or their next change; the optional code still works. Switching organization inside the app without signing in again comes later |
| D42 | Where the wiring between modules lives | `backend/src/connect/composition/<module>/`: `wiring.py` builds the module's services, the other files are its ports, checks and message templates, each answered by the modules around it. `hosts/` keeps only the process folders (api, bff, continuous_worker, scheduler, workflow_worker, intelligence, plus migrate, load and hl7_listener), which call the composition. Import-linter forbids `connect.composition` wherever it forbids `connect.hosts`. The old `worker` host is folded into `continuous_worker` (`relay.py`, `handlers.py`) | Blueprint 03 lists only process folders under `hosts/` and names no home for wiring; modules may not import each other, so the wiring cannot live in a module. It had grown to 88 files flat in `hosts/` beside the process folders (14 Dec 2026) |
| D43 | Layout of `AIDocs/` | Plain lowercase folders mapped in `AIDocs/README.md`: `blueprint/` (the approved source, unedited), `architecture/` (this file, repository ADRs, database, security), `modules/`, `product/`, `requirements/`, `ui/`, `operations/` (deployment and runbooks), `testing/` (with AI evaluation cases), `engineering/`, `factory/` (developer agents: factory policy, agent policy, tool permissions). Brand tokens moved to `ui/packages/design-tokens/tokens/brand.tokens.json` | Blueprint 03 names `AIDocs/10-EngineeringStandards/`, `AIDocs/11-Agent` and `03-Architecture/`; those are now `engineering/`, `factory/` and `architecture/`. One-line placeholder folders were folded into their section README (14 Dec 2026). `12-Modernization` and `14-Demo-Delivery` move to `modernization/` and `delivery/2026-12-demo/` after the December demo branches merge |
| D44 | How the shared cache is used | `platform/cache.py` over the ADR-013 client: namespace `ca`, key `ca:t:{tenant}:v{schema}:{family}:{generation}:{key}`, every read falls back to the database, every entry expires within a day, invalidation after commit by forgetting a key or bumping the family generation (no key scans). First use: the `/auth/me` session. Design: [caching.md](caching.md) | 01 §8 and the base capability table set the rules but not the service |
| D44 | Every client route declares a permission | `backend/tests/architecture/test_route_permissions.py` reads `contracts/openapi.json`: every operation under `/api/v1/tenants/{tenant_id}/` carries `x-required-permission` with a code in the catalog, or is on an exact, commented allow-list (a person's own notifications, shared reference data). Stale allow-list entries fail too | Blueprint 09 makes `needs` the route gate but nothing stopped a new route without one. 1,779 routes declared it on 15 Dec 2026; the 15 that do not are the allow-list. The reference `.../mine` POST and PUT routes are open to any member and need a person's check |
| D45 | Prompt version on every AI call | `metered(..., prompt_version=...)` records the prompt's version on each `ai_usage_call` row (pl_0010) beside model, feature and AI employee. A label only, never prompt text. The concierge passes `CONCIERGE_PROMPT_VERSION`; other features pass theirs as they adopt it | PD-1 (AI gateway) is Proposed and names no prompt registry. Without the version, an accuracy change cannot be tied to the prompt change that caused it |
| D46 | AI feature kill switch | `ai_feature_switch` (pl_0010): a row turns one feature off for one organization, or (no organization) for all. `MeteredLanguageModel` refuses new work with `AiFeatureSwitchedOff` (an `LlmError`), so callers send the work to a person as they already do for `AiLimitReached`; started work finishes. The meter reads the switches with the limits, once a minute | PD-1 asks for a per-tenant, per-feature off switch; the meter's gate was the one place every model call passes. Up to a minute to take effect, and not before a host's first read after it starts; if that read fails the last known switches stay. The staff route to flip a switch, with its audit entry, comes later; until then a row is added by hand |
| D47 | AI evidence and corrections | The evidence shape for every AI-filled value is intake's `Evidence` (page, quote, box, reader score) plus the model and prompt version; it moves to `integrations/ports.py` beside `PageBox` when the patient and order rebuild adopts it, not before. A person's fix of an AI value is the existing `intake.field_corrected` event (`intake.field_confirmed` when kept), with `versions` carrying `model` and `prompt` (D45); ids and field codes only | Intake already has two `Evidence` types and the correction event already reaches Connect Intelligence; a third type with no user would be dead code |
| D48 | Trace export | The API host sends traces over OTLP to the cluster's OpenTelemetry collector (blueprint 02: Azure Monitor via the collector). Spans: FastAPI routes (health excluded), asyncpg statements without parameters, outbound httpx calls. Before export every span is scrubbed: a URL keeps only its host and, for our own routes, the route template (paths can carry tokens), query strings are dropped, exception events keep only the type, error statuses lose their description. Off until `CONNECT_OTEL_EXPORTER_OTLP_ENDPOINT` is set; TLS unless the endpoint is plain `http` (the in-cluster collector). The worker and scheduler hosts are not traced yet | `configure_telemetry` set a tracer provider with no exporter, so traces went nowhere. The SQLAlchemy instrumentation does not support SQLAlchemy 2.1, so statements are traced at the asyncpg driver. The collector still uses its debug exporter: sending to Azure Monitor needs the Application Insights connection string and a collector change in `deploy/` |
| D49 | Authorization base: the permission rule, the cached access snapshot, `/auth/me/access`, and third-party applications | One rule for every caller (feature enabled and active, functionality active, role grants plus own grants, deny wins), decided in one query into a per-caller snapshot; the snapshot is cached with the session (30 min sliding, 8 h absolute), cleared after commit and through the outbox; staff and applications reach client routes only where a route opts in; applications are Hydra client-credentials clients (`private_key_jwt` preferred) holding a role plus overrides, capped by their owner. Design: `AIDocs/architecture/authorization-base.md` | Keeps codes as table keys and screen/operation code pairs; module switches are tied to features later (approved 2026-12-15) |
| D22 | When a tenant gets a database | When its owner verifies their email (sign-up) or when staff create it; a `tenant_operation` of kind `provision` is queued in the same transaction and the worker runs it | Unverified sign-ups never cost a database; purging them leaves nothing behind |

## Tenancy facts (from 16, 17, 05a, 017)

- Control plane: `tenant_registry` (key, status, cluster_id, data_region, tier,
  database_reference — a secret path, never a password, database_name, schema_version,
  migration_state, migration lease, concurrency_token …), `tenant_cluster` (one row in v1),
  `tenant_host` (verified hosts only resolve), `tenant_operation`, `tenant_lifecycle_event`.
- States: provisioning, provision_failed, active, suspended, retired, purged. Before
  authentication: provisioning → 503 `tenant_provisioning`; provision_failed → 503
  `tenant_unavailable`; suspended → 403 `tenant_suspended`; retired/purged/unknown → 404
  `tenant_not_found` (one code path).
- Resolution: verified host or `X-Tenant-Key`; token `tid` must match. L1 cache 30 s (negative
  60 s), LRU 10 000; control plane down → serve positive hits up to 15 min, then 503.
- `TenantEngineCache`: LRU 150 engines (api) / 64 (workers), idle dispose 300 s / 900 s,
  pool 1+3, pool_timeout 5 s, pre_ping, recycle 900 s; created in lifespan, never global.
- Provisioner: reserve key → create roles and DB (direct DSN) → tenant migrations → definition
  sync → storage prefix → DEK → first-admin invite → active; failure → provision_failed.
- Migration runner: control_plane → platform → tenants sequentially; per tenant lease, restore
  point, `alembic upgrade head`, definition sync, role GUCs; retry 1/5/15 min, then quarantine;
  one canary tenant first; never on host start.
- Role timeouts: app 15 s statement / 3 s lock / 15 s idle-in-tx; worker 120/5/60; migrate 0/3/300.

## Hosts, jobs and runtime facts (from 08, 21, 01, 05a, 20, 22)

- Hosts under `backend/src/connect/hosts/{api,bff,continuous_worker,scheduler,workflow_worker,intelligence}`;
  api/bff run Gunicorn + `uvicorn_worker.UvicornWorker`; workers are single asyncio processes.
- Readiness = control-plane DB + platform DB (cache degraded-tolerant); never a tenant DB.
  Per-tenant circuit breaker: open after 5 failures or 50 % of 20 (min 10) in 30 s → 503
  `tenant_database_unavailable`, Retry-After 30.
- Outbox/inbox/dead_letter/idempotency/workflow_instance/audit live in each **tenant** DB;
  `job_definition`, `job_trigger`, `job_fire`, `job_tenant_binding`, `tenant_work_item` in the
  **platform** DB. Workers poll `tenant_work_item`, never every tenant DB.
- Scheduler: leader-elected, misfire policy per trigger (fire-now / skip / fire-all), unschedule
  never deletes, production refuses an in-memory store.
- ApiResponse: `{success, status, code, message, data, errors[{field,code,message}], correlation_id}`;
  validation errors are HTTP 400 `validation_failed`, never 422.
- Runtime: nothing blocks the loop; banned sync APIs (requests, psycopg2, smtplib, time.sleep,
  sync SQLAlchemy …) enforced by Ruff ASYNC + banned-api and import-linter; CPU work > 50 ms
  goes to a process pool or a job; every external await has a timeout.
- Egress through `SafeAsyncTransport` (https/443, resolved-IP pinning, no redirects beyond 2).
- Logs: structlog with the denylist processor; every line carries `tenant_key` and `correlation_id`.

## Identity facts (from 015, 09, 13, 19)

- Users, roles, `user_session` (no tokens), TOTP and WebAuthn factors, and the RBAC catalog
  (`auth_feature`, `auth_functionality`, `role_permission`, `user_permission`, levels Deny 0 /
  Read 1 / Write 2, deny wins) live in **tenant** databases. Hydra's own DB is separate.
- Tokens: user access JWT ES256 15 min; web refresh 8 h idle / 24 h absolute; mobile 30 d / 90 d;
  every token carries `tid`; Api returns 403 `tenant_token_mismatch` when `tid` differs.
- Step-up: 401 `insufficient_user_authentication` with `acr_values="mfa"`.
- Routes declare `Depends(require_permission(code, level))`, which emits
  `x-required-permission` in OpenAPI; the UI permissions package is generated from it.
- Audit: hash-chained `audit_entry` per tenant (chain_seq, prev_hash, entry_hash), insert-only.
- Crypto: per-tenant DEK wrapped by Key Vault; AES-256-GCM field encryption; blind index.

## Deployment facts (from 15, 20, 22, ADR-004)

- Dockerfiles in `infrastructure/docker/`, one per host and per web app; images signed (cosign),
  SBOM + SLSA provenance, pushed to ACR by digest.
- Probes `/health/live`, `/health/ready` (never touches a tenant DB), `/health/startup`.
- Control-plane and platform migrations run before rollout; the tenant fleet migrates after it
  (sequential, retry ×3, quarantine, canary tenant).
- Flexible Server 18 with built-in PgBouncer, `max_prepared_statements` 200, backups 35 days.
- SLOs: api 99.9 %, read p95 ≤ 300 ms, write p95 ≤ 800 ms, outbox p95 ≤ 30 s.

## Frontend facts (from 11–14, decisions 002–010)

- React 19.2, TS strict, Vite 8 + React Compiler, Tailwind 4, Base UI only inside `ui-web`,
  TanStack Query, React Hook Form + Zod, TanStack Table grid, ECharts, Orval from OpenAPI,
  React Router data mode with a route manifest per app, Expo SDK 56 for mobile.
- Feature mapping: `home`, `concierge` → marketing-web; `auth`, `workspace`, `employees`, `sam`
  → main-web; `admin` → admin-web.
- No tokens, prompts or permissions in browser storage; `localStorage` only for theme/density.
