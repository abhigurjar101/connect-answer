# Connect Answer AI

Connect Answer hires AI employees for a tenant: Sales, Service, Billing, and Intake. This repository is the skeleton. The tenants module is the only business module that exists today.

## Layout

- `backend/` — FastAPI API, outbox worker, and APScheduler process
- `database/` — Alembic migrations, row-level security, and synthetic seed data
- `ui/` — pnpm workspace: `apps/marketing-web` (public site and chat), `apps/main-web` (client sign-in and `/app`), `apps/admin-web` (staff `/admin`), `apps/mobile` (Expo), shared `packages/*`, Playwright in `tests/`
- `contracts/openapi.json` — exported from the API
- `AIDocs/` — product and engineering documents
- `.ai/` — developer-agent rules, separate from the product AI runtime
- `infrastructure/` — Dockerfiles (`docker/`), Azure OpenTofu (`providers/azure`) and per-environment values (`environments/`)
- `deploy/` — Kubernetes manifests (Kustomize), Argo CD applications and Kyverno policies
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
uv run connect-migrate control-plane
uv run connect-migrate platform
uv run connect-migrate fleet
uv run connect-api
```

The web app runs with `pnpm dev` at <http://localhost:5173>. The API is at <http://localhost:8000>. Local sign-in uses `CONNECT_ENV=local` and `CONNECT_AUTH_DEV_BYPASS=true`. Copy names from `.env.example`. Leave values empty there; set them only in an untracked `.env`.

Docker Compose starts PostgreSQL 18 with pgvector (databases `connect_control_plane`, `connect_platform` and `hydra` are created on first start), Valkey on 6379, Mailpit (UI on 8025), and Azurite for Azure Blob on 10000. Optional profiles:

| Profile | Adds |
| --- | --- |
| `hydra` | Ory Hydra v26.2.0 on 4444/4445; login, consent and logout go to the BFF on `localhost:8010` |
| `intelligence` | The intelligence host on 8020 |
| `clamav` | ClamAV on 3310 |
| `rabbitmq` | RabbitMQ 4.2 (optional broker, ADR-005) |
| `s3` | MinIO on 9000 for the S3 adapter (the default store is Azurite; its image may need a registry login) |
| `full` | Every backend host (api 8000, bff 8010), the migration run, Hydra with the BFF's client, and the three web apps behind a local ingress on 8100–8102 |

```powershell
docker compose --profile hydra up -d
docker compose --profile full up -d --build
```

With `full`: the client app is <http://localhost:8101> (register an organization; open the verification mail in Mailpit on <http://localhost:8025>, then sign in), and the staff portal is <http://localhost:8102> with the local staff sign-in.

The application never connects as the database owner; migrations do.

## Deployment

Production runs on Azure: AKS, PostgreSQL Flexible Server 18 with PgBouncer, Azure Managed Redis, Blob Storage and Key Vault (ADR-004). A merge to `main` builds and signs one image per host and per web app, runs the control-plane and platform migrations, and releases through Argo CD to stage, then to prod after approval. See `AIDocs/09-Deployment/README.md` for the flow and the runbooks (first provisioning, deployment, rollback, restore drill), `deploy/README.md` for the Kubernetes layout, and `infrastructure/providers/azure/README.md` for OpenTofu.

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
