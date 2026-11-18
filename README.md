# Connect Answer AI

Connect Answer hires AI employees for a tenant: Sales, Service, Billing, and Intake. This repository is the skeleton. The tenants module is the only business module that exists today.

## Layout

- `backend/` — FastAPI API, outbox worker, and APScheduler process
- `database/` — Alembic migrations, row-level security, and synthetic seed data
- `ui/` — pnpm workspace: `apps/marketing-web` (public site and chat), `apps/main-web` (client sign-in and `/app`), `apps/admin-web` (staff `/admin`), `apps/mobile` (Expo), shared `packages/*`, Playwright in `tests/`
- `contracts/openapi.json` — exported from the API
- `AIDocs/` — product and engineering documents
- `.ai/` — developer-agent rules, separate from the product AI runtime
- `infrastructure/` — Render, the AWS pieces, and Docker
- `.azuredevops/` — pipelines and the pull request template

## Local work

```bash
make bootstrap
make dev
```

On Windows without `make`:

```powershell
powershell -File scripts/setup/bootstrap.ps1
docker compose up -d
uv run --directory backend alembic upgrade head
uv run connect-api
```

The web app runs with `pnpm dev` at <http://localhost:5173>. The API is at <http://localhost:8000>. Local sign-in uses `CONNECT_ENV=local` and `CONNECT_AUTH_DEV_BYPASS=true`. Copy names from `.env.example`. Leave values empty there; set them only in an untracked `.env`.

Docker Compose starts PostgreSQL, Mailpit, and an S3-compatible store. The MinIO image is no longer published to a public registry this project can pull, so local object storage is [S3Mock](https://github.com/adobe/S3Mock) on port 9090. Point `CONNECT_S3_ENDPOINT_URL` at `http://localhost:9090` and `CONNECT_S3_BUCKET` at `connect` when you exercise uploads. The application connects as `connect_app`, a role that cannot bypass row-level security. Migrations connect as the database owner.

## Checks

```bash
make lint
make test
make export-openapi
```

Integration tests start PostgreSQL with Testcontainers when Docker is running. Set `CONNECT_TEST_DATABASE_URL` to use a database that is already up. Without either, the database tests are skipped, and those are the ones that prove tenant isolation.

On Windows without Docker, `scripts/setup/test-db.ps1` runs a second, throwaway PostgreSQL from the installed binaries on port 5544, apart from the development database:

```powershell
.\scripts\setup\test-db.ps1 start
$env:CONNECT_TEST_DATABASE_URL = (.\scripts\setup\test-db.ps1 url)
uv run pytest
```

It does not start with Windows. Run `start` again after a restart. Never point `CONNECT_TEST_DATABASE_URL` at a database you want to keep: the tests empty its tables.
