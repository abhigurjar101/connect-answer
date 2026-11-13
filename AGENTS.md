# Agent instructions

Read this file first. Developer-agent policy lives in `AIDocs/11-Agent` and `.ai/`. The product AI runtime lives in `backend/src/connect/ai` and is a different thing.

## Product shape

Connect Answer is a modular monolith. Render runs three processes: the API, the outbox worker, and the scheduler. There is no workflow engine.

The web client is one Vite app. Clients use `/app`. Staff use `/admin`.

The `tenants` and `concierge` modules exist. Add another module when its first use case is being built, using the layout in `backend/src/connect/modules/README.md`.

## Boundaries

Domain code does not import FastAPI, SQLAlchemy, or Pydantic. Application code does not import FastAPI or SQLAlchemy. Modules depend on `connect.integrations.ports`, not on vendor packages.

Tenant-owned rows are protected by PostgreSQL row-level security. The API copies the verified principal into transaction-local settings. It does not trust a tenant id from the browser as authority.

`CONNECT_AUTH_DEV_BYPASS` works only when `CONNECT_ENV=local`.

## Data

Do not commit PHI, secrets, or production data. Logs pass through the redaction processor. Outbox delivery logs the event type and id.

## Checks

From the repository root: `uv run ruff check backend scripts`, `uv run ruff format --check backend scripts`, `uv run pyright`, and `uv run pytest`. Export OpenAPI with `uv run python scripts/build/export_openapi.py` and keep `contracts/openapi.json` in sync.
