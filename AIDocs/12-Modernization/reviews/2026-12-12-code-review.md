# Code review of Connect Answer AI, 2026-12-12

**Branch:** `main` · **Scope:** platform, intake/orders/coverage and the AI, UI, security, business-rule parity with .NET, schema parity with MySQL, demo readiness · **Method:** checks run locally plus reading the code; every finding cites a file.

## Verdict

Keep the repository and the platform. Rebuild patient, order, insurance and fax intake in place on a relational schema, reusing the domain rule functions and the intake AI logic. Freeze the other converted modules and the Classic UI. Confidence about 80%; the main uncertainty is the timeline, not the direction.

## Two scores

The scores below are out of 10 and come from the review. They measure different things. Do not read the first list as readiness.

| Built against the blueprint | Score | Ready against client expectations | Score |
|---|---|---|---|
| Platform foundation | 8 | Qualification against LCDs | 5 |
| Sign-in and security | 7 | Document reading | 5 |
| Business rules | 7 | Eligibility and benefits | 5 |
| Intake AI | 7 | AI intake, end to end (all 12 steps) | 4 |
| Patient and order data design | 3 | Prior authorization | 4 |
| Screens and user experience | 3 | Audit trail | 3 |
| Monitoring and alerts | 2 | AI across the product | 3 |
| Moving existing data | 1 | Permission-driven screens | 3 |
| | | Self-learning from feedback | 2 |
| | | Alerts before users notice | 2 |
| | | Events that trigger follow-up | 2 |
| | | Patient consent and AI notices * | 2 |
| | | Usage meters and contracts | 2 |
| | | Built-in reports | 2 |
| | | 48-hour turnaround measured on every order * | 1 |
| | | Data ingestion and archive | 1 |
| | | Report a problem, get it fixed | 0 |

The expectations list covers only the items raised so far ([expectations.md](../expectations.md)); the full set is larger. December raises the intake-related rows to first working versions under decision D-11.

Changes to the list:
- **Client set-up (control plane)** is not scored here. It stays in the staff portal, as in the old system.

**AI intake, end to end: 4.** This row is the roll-up of the 12 steps in "When intake is complete":
- 2 steps exist: receiving and classifying the document, and matching the patient.
- 8 are partial.
- 2 are missing: patient cost with ABN, and the hand-off with the turnaround clock stopped.

The AI reading itself is strong (intake AI scores 7 against the blueprint). The score is held down by the steps around it.

Three core intake rows. Qualification, eligibility and prior authorization are the core of complete intake. See "When intake is complete" in [the module note](../modules/patient-order-insurance.md).

- **Eligibility and benefits: 5.**
  - **Exists:** Availity and DigiDMS eligibility adapters (`integrations/eligibility`), Availity and Optum clearinghouse adapters, and coverage eligibility services and routes. The same-or-similar check runs through a browser agent on the DME portal (`integrations/dme/bonafide.py`). A simulator is available.
  - **Missing:** the benefit detail is cut to 4 figures, so there is no remaining deductible or coinsurance for a patient cost estimate. Also missing: primary and secondary order, a re-check before delivery, and proof against live payers. The adapters have not been run against live payers in this review.
- **Qualification against LCDs: 5.**
  - **Exists:** `modules/intake/domain/lcd_seeds.py` seeds questions for 6 Medicare LCDs: L33370, L33718, L33788, L33797, L33820, L33822. That covers nebulizers, PAP, manual wheelchairs, oxygen, hospital beds and glucose monitors. The questions include the written order, face-to-face and refill evidence. There is also an LCD version check (`domain/lcd.py`), the rules studio and diagnosis mapping.
  - **Missing:** other LCDs, such as orthoses, support surfaces and CGM supplies. Also commercial and Medicare Advantage policies, and automatic LCD updates.
- **Prior authorization: 4.**
  - **Exists:** authorizations with lines, usage and log, and `decide_authorization`.
  - **Missing:** the CMS required list and probationary list kept current, the Medicare exemption (old rule 36), the guard against cancelling an authorization linked to an open order (old rule 38), and electronic submission to payers.

Items marked * are industry must-haves from the [capability checklist](../capability-checklist.md) that clients have not raised yet:
- **Patient consent and AI notices** (1.2, 1.3): 2. Consent fragments exist in contacts, messaging and outreach; there is no single ledger and no state AI notice.
- **48-hour turnaround measured on every order** (2.1): 1. A few `due_at` fields exist; there is no clock, stage timers or breach view.

## History and size

- 61 commits since 2026-11-12, almost all by one developer, AI-assisted.
- About 522k lines of backend source, 64k lines of tests, 240k lines of TypeScript (half is the generated Orval client).
- Commit `d2478181` (2026-12-10, "Classic UI port: the backend the classic screens call") added 921,816 lines in 2,474 files. Commit `127c7fa7` added 114k lines in 3,411 files. Neither could be reviewed.
- Largest files:
  - `modules/intake/application/engine.py`: 10,533 lines, one class with about 250 methods.
  - `modules/intake/api/routes.py`: 4,899 lines.
  - `integrations/ports.py`: 3,193 lines.

## Checks

| Check | Result |
|---|---|
| `uv run ruff check backend scripts` | Clean |
| `uv run lint-imports` | 147 of 147 contracts kept |
| `uv run pyright` (strict) | 0 errors (after `uv sync --all-packages --group dev`) |
| `uv run pytest` | 4,524 passed, 471 skipped (database tests: no `CONNECT_TEST_DATABASE_URL`) |
| main-web `tsc`, ESLint | Clean |
| main-web Vitest | 60 of 359 failed locally (Node 26, jsdom storage); UI tests are not in CI |

## Platform (keep, about 75% confidence)

Strong:

- **Database per tenant:** `platform/persistence/databases.py:124` is the only way in. It has an LRU engine cache, a per-tenant breaker and the blueprint pool sizes. Readiness never touches a tenant DB (`hosts/api/health.py:31`).
- **Module isolation is stricter than the blueprint:** no cross-module imports except `reference`, ports wired in hosts, domain free of FastAPI, SQLAlchemy and Pydantic.
- **Audit hash chain** set by a trigger, insert-only, verified independently (`t_0004`, `persistence/audit_log.py`).
- **Request and route handling:** error envelope with validation as 400; `needs(code, level)` on routes; field encryption with per-tenant keys; TOTP and passkeys.
- **Background work:** outbox and inbox in tenant DBs; scheduler leader lock and misfire policy.
- **The schemas carry real constraints:** a GiST no-double-booking exclusion in scheduling, immutable inventory movements.

Gaps:

| Severity | Finding | Where |
|---|---|---|
| Critical | Staff principals skip every tenant and permission check; no role scoping, no emergency-access audit | `platform/auth/principal.py:21`, `platform/auth/permissions.py:116`, `platform/security/policies.py:25` |
| High | Field change trail written in the same transaction from `after_flush`; misses ~600 Core/raw SQL writes | `platform/persistence/change_trail.py:157` |
| High | No `concurrency_token` or 409 in business modules | modules |
| High | No data path from MySQL; loader covers order types and AI configs from CSV | `modules/loader/domain/legacy_tables.py` |
| Medium | Audit chain barely used (0 writers in inventory, scheduling, payables); advisory lock serialises audited writes per tenant | `t_0004:86` |
| Medium | Billing and scheduling use UTC or server dates; ~21 defaults to `America/New_York` | `modules/billing/application/claims.py:254`, `modules/scheduling/api/routes.py:1322` |
| Medium | Tracing has no exporter; logs bind only `request_id`; redaction matches exact key names | `platform/observability/telemetry.py:12`, `hosts/api/app.py:304`, `platform/observability/redaction.py` |
| Medium | IDs are UUIDv4 (~895 call sites) | `platform/common/ids.py:7` |
| Medium | Scheduler opens every tenant DB in turn in one leader process | `hosts/scheduler/main.py:119`, `platform/jobs/fanout.py:151` |
| Medium | Migration safety check guards a dead Alembic line | `backend/alembic.ini:2`, `scripts/compliance/check-migrations-immutable.sh:5` |
| Low | Outbox backoff differs from D11, no dead-letter table | `platform/messaging/relay.py:23` |
| Low | Breaker half-open lets all requests through | `platform/persistence/tenant_engines.py:84` |
| Low | 39 sync `httpx.Client` uses; no `SafeAsyncTransport` | integrations |

Branch note: other branches carry migrations with the same revision ids but different parents (gaps 0067, 0068, 0092, 0094, 0100, 0105, 0106, 0109, 0112 on `main`). Merging branches means re-basing the chain.

## Intake, orders, coverage and AI

- Intake ~76k lines in 171 files; orders 28k; coverage 21k. Their unit tests passed: 1,467.
- It is a redesign, not a port: snake_case tables, sealed PHI, pure domain code, tenant access through `get_databases(...).tenant(...)`, `needs()` on every authenticated route.
- **AI design (keep):**
  - PHI only goes to Azure OpenAI in our subscription (`hosts/ai.py:86`).
  - `MeteredLanguageModel` records usage and enforces monthly limits.
  - Pages are read twice independently, and a value is kept only if its quote is on the page (`model_reader.py`).
  - Disagreements become "Needs you" items.
  - Golden-set release gate (`ai/evaluations/intake_reading.py`).
  - Learning is approved hints (`learning.py:158`).
  - OCR is Azure Document Intelligence.

Legacy fax bug patterns:

| Bug | Status |
|---|---|
| Duplicate orders from several PDFs | Mostly fixed (`engine.py:4562`); on-hold orders not considered |
| Failed faxes re-run every job | Fixed: bounded retries, then a person (`engine.py:2717`) |
| OCR stuck in Running | Fixed: every exception ends in `failed`, lease expires (`engine.py:2100`) |
| Opaque null-reference failures | Fixed: `NotConnected` with a name (`engine.py:1004`) |
| Raw exception text shown | Mostly fixed; 26 `str(error)` sites rely on adapter messages |
| No single-flight per fax | Fixed for reading; not for other stages |
| Multi-patient copy of insurance and address | Fixed (`domain/sorting.py:132`) |
| LLM skips a clinical fax silently | Fixed, except a fax both sorters call junk is closed without a person (`engine.py:2511`) |
| Queue replay duplicates | Fixed (`collector.py:276`) |
| Empty OCR gives garbage | Fixed (`documents/azure.py:196`) |
| Missing config fails silently | Fixed: becomes a task |

Findings:

- **Engine god class (High):** `engine.py:1322–10533`.
- **Lost updates (High):** `save_case` is an unconditional UPDATE (`repository.py:1701`); `PUT /orders/{id}` is last-writer-wins.
- **Medium:**
  - Intake imports other modules' domain code (60 imports from `coverage.domain`).
  - Model and reader ports are synchronous and run through `to_thread`.
  - OCR words are stored in a plaintext tsvector (`documents/infrastructure/manage_repository.py:183`).
  - Dates are stored as text.
  - Case state is kept as strings in a JSONB `marks` set.
  - There are 94 back-compat paths for development-only data.

## UI (keep the foundation, rebuild the screens)

- Strict TypeScript: only 2 `any` and 0 `ts-ignore`.
- Versions match the blueprint, boundaries are lint-enforced, there is one API transport, and main-web keeps no tokens.
- The permission catalog is generated from `x-required-permission`.
- main-web is 120k lines, of which Classic is 81k (68%). Classic deliberately copies the old menu, labels, field order, grid columns, colours and spacing (`src/classic/README.md`).
- The new look has no orders, patients, billing or inventory screens. Its AI intake screens are on the unmerged branch `origin/intake-employee-plan-and-next-steps`.

Findings:

- **High:**
  - Almost no AI in the UI on `main`.
  - UI checks not in CI.
  - Two data-access styles: 633 hand-written `apiCall` paths and 1,046 hand-written types; new-look screens use `useState`/`useEffect` instead of TanStack Query.
  - Switching tenant leaves old tenant data in the cache (`ui/packages/cache-policy/src/index.ts:66`).
- **Medium:**
  - Staff MSAL tokens in `sessionStorage` (`ui/apps/admin-web/src/app/staffAuth.tsx:83`).
  - No Base UI facades; main-web does not use `@connect/data-grid`.
  - Super Admin pages inside the tenant app.
  - Permission checks are untyped strings.
  - Files over 1,200 lines.
- **Low:**
  - No i18n.
  - About 136 hex colours.
  - No accessibility lint or visual regression.
  - Raw `fetch` for downloads.

## Security and permissions (keep and fix)

| Area | Rating |
|---|---|
| Authentication: BFF with PKCE S256, `__Host-` cookie, CSRF header plus Origin check, Argon2, lockout, back-channel logout | Strong |
| Route RBAC: 1,779 of 1,907 tenant routes declare `x-required-permission`; `test_tenant_permissions.py` enforces it; deny-wins tested | Strong |
| Record and branch scoping: only contact lists; get-by-id unscoped; orders and intake unscoped | Weak |
| Module and plan gating: `require_module` never called | Missing |
| AI: copilot and agents intersect tool and user permissions; injection framing on fax and records | Adequate to strong |
| UI: no "my permissions" endpoint, so members see every menu item; navigation not permission-driven; permission cache 5 minutes | Weak |
| Hygiene: body limits, CORS allow-list, nginx headers, crawler SSRF guard, Twilio signatures; no general rate limit, no upload scanning | Adequate |

Other gaps:

- Hydra audience check is off by default (`platform/config/settings.py:88`).
- `acr`/`amr` are parsed but never used for step-up.
- The Entra key set is fetched on every request (`platform/auth/dependencies.py:84`).
- No systematic cross-tenant or branch-scope test.

Compared with legacy, the new code is better on permission levels, per-user overrides and route coverage. It is worse on branch scoping and on dynamic menus and cards.

## Demo readiness

| Item | Today |
|---|---|
| Provisioning creates a tenant DB with catalog and default roles | Yes (`modules/tenants/infrastructure/fleet.py`) |
| Real sign-in without dev bypass | Code exists; not verified locally |
| Demo seed (branches, order types, payers, doctors, fee schedules, users) | Missing; `database/*/seed_data` are READMEs |
| Reference lists | ~43 lists in code with tenant overrides; HCPCS and ICD from CMS files per tenant |
| Tenant settings | ~30 typed tables (legacy ~320 keys); not cached |
| Integration credentials | Key Vault paths; no admin screen, no rotation process |
| Caching | Redis adapter unused |
| Dashboard | Static cards with live counts; configured dashboards not rendered |
| Jobs | ~62 scheduler jobs; fax polling every 5 minutes; no per-tenant enablement |
| Local and Azure run | docker-compose and Kustomize/OpenTofu present; Vite dev fails in a path with `%20` |

## Changeability

- **What makes the code safe to change:** strict types end to end, a generated API client, enforced boundaries and behavioural tests.
- **What makes it costly:** one field (`order_date`) touches about 85 files in 12 folders, including 13 host-wiring files (about 24k lines of composition code). The hand-written UI types also hide drift from the compiler.
- This is why patient, order and insurance are rebuilt rather than modified.
