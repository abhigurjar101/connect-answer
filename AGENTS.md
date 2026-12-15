# Agent instructions

Read this file first. Developer-agent policy lives in `AIDocs/factory` and `.ai/`. The product AI runtime lives in `backend/src/connect/ai` and is a different thing.

The target architecture is the approved platform blueprint. What we adopt from it, the decisions where it is silent, and the order of work are in `AIDocs/architecture/blueprint-adoption.md`. Read it before changing persistence, hosts, identity, the frontend layout or deployment.

## Product shape

Connect Answer is a modular monolith on Azure (ADR-004). Its processes are the API, the outbox worker, the scheduler, and the release-time migration runner `connect-migrate`; the BFF, workflow worker and intelligence hosts are being added.

The frontend is the pnpm workspace in `ui/` (blueprint ADR-008): `ui/apps/marketing-web` (public site and website chat), `ui/apps/main-web` (client sign-in and the `/app` workspace, signed in through the BFF), `ui/apps/admin-web` (staff portal at `/admin`) and `ui/apps/mobile` (Expo). Shared code lives in `ui/packages/*`; no app imports another app. Check it with `tools/verify-ui.ps1`.

Modules: `tenants`, `identity`, `plans`, `concierge`, `outreach`. Add another module when its first use case is being built, using the layout in `backend/src/connect/modules/README.md`.

## Boundaries

Domain code does not import FastAPI, SQLAlchemy, or Pydantic. Application code does not import FastAPI or SQLAlchemy. Modules depend on `connect.integrations.ports`, not on vendor packages.

`backend/src/connect/hosts/` holds only the process entry points (one folder per host). Wiring that builds a module's services and connects its ports to other modules lives in `backend/src/connect/composition/<module>/` (decision D42); only hosts and tests import it.

## Data and tenancy

Database per tenant (ADR-002). Three Alembic lines under `database/`:

- `control_plane`: one shared database for the tenant registry (`tenants`), clusters, hosts, lifecycle, and, until identity moves into tenant databases, people, memberships, billing and staff tables. These transitional tables keep their row-level security (decision D20); the API copies the verified principal into transaction-local settings.
- `platform`: one shared database for jobs, `tenant_work_item`, platform events and website leads.
- `tenant`: one database per tenant for every tenant-owned table (`sales_*`, profiles, branches, its own outbox). No row-level security there; the database is the boundary.

Reach a tenant's data only through `get_databases(settings).tenant(tenant_id)`. Never trust a tenant id from the browser as authority; check it against the principal. Migrations never run on host start: `connect-migrate control-plane`, `platform`, then `fleet`. Production migrations are forward-only (ADR-007).

`CONNECT_AUTH_DEV_BYPASS` works only when `CONNECT_ENV=local`. The local secret store works only in `local` and `dev`.

Do not commit PHI, secrets, or production data. Logs pass through the redaction processor. Outbox delivery logs the event type and id.

## Developer factory

Claude Code agents build Connect Answer through a small, growing factory. Policy: `AIDocs/factory/connect-answer-ai-factory.md`. Lanes: `.ai/factory/lanes.toml`.

Use the project skills in `.claude/skills` whenever they apply, without being asked:

- `verify` before every commit and before calling a change done.
- `deliver-change` for a feature or phase slice; `fix-bug` for a defect.
- `add-migration` for any schema change, `add-module` for a new module, `ai-behaviour-change` for product AI (`backend/src/connect/ai`), `invariant-scenario` for protected tests.
- `deep-research` for a competitor or industry study under `AIDocs/product` (the Harmony folder pattern). Factory and tooling research stays in `AIDocs/factory/research`.
- `factory-grow` after a change merges, after an escaped defect, or when an instruction repeats.

Team plugins and vendored skills (listed in `.claude/skills/THIRD_PARTY.md`) cover the stack and the healthcare domain: use them when they fit, without being asked. When one of them and a factory skill both fit, follow the factory skill; when one disagrees with this file, this file wins. Never send PHI or tenant data to a hosted MCP server (context7, healthcare lookups, docs).

Roles live in `.claude/agents` (spec-analyst, test-author, implementer, reviewer, qa). The implementer may not edit protected tests or gates. A change's lane is the strictest lane of any file it touches; a person approves every amber and red pull request.

## Checks

From the repository root: `uv run ruff check backend scripts`, `uv run ruff format --check backend scripts`, `uv run pyright`, `uv run lint-imports`, and `uv run pytest` (database tests need `CONNECT_TEST_DATABASE_URL`, a superuser on a throwaway server; `CONNECT_TEST_DB_PREFIX` separates parallel runs). Export OpenAPI with `uv run python scripts/build/export_openapi.py` and keep `contracts/openapi.json` in sync.
