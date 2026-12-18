# Connect Answer AI

Connect Answer AI is a multi-tenant healthcare operations platform that hires AI employees (Sales, Service, Billing, and Intake) to automate patient intake, outreach, scheduling, orders, compliance, documents, resupply, billing, and customer concierge workflows.

It is built as a **modular monolith on Azure** with a **database-per-tenant** isolation model (ADR-002, ADR-004).

---

## Table of Contents

- [Architecture & Layout](#architecture--layout)
- [Backend Modules & Hosts](#backend-modules--hosts)
- [Full Tech Stack](#full-tech-stack)
- [Groq Tools, Models & Integrations](#groq-tools-models--integrations)
- [Local Development](#local-development)
- [Docker Compose Profiles](#docker-compose-profiles)
- [Deployment & Infrastructure](#deployment--infrastructure)
- [Checks & Testing](#checks--testing)

---

## Architecture & Layout

```text
.
├── backend/          # Python 3.14 modular monolith (FastAPI, SQLAlchemy async, Alembic, AI runtime)
├── database/         # Three Alembic migration lines: control_plane, platform, tenant (+ RLS)
├── ui/               # pnpm monorepo (apps: marketing-web, main-web, admin-web, mobile; packages/*)
├── contracts/        # OpenAPI spec (openapi.json) exported from the API
├── infrastructure/   # Dockerfiles, Azure OpenTofu (providers/azure), per-environment configs
├── deploy/           # Kubernetes manifests (Kustomize), Argo CD apps, Kyverno policies
├── scripts/          # Setup, dev, and build scripts (e.g. export_openapi.py, test-db.ps1)
├── tools/            # Verification helpers (e.g. verify-ui.ps1)
├── AIDocs/           # Architecture decision records, blueprint adoption, Groq API reference, runbooks
├── .ai/              # Developer-agent factory policy & lanes (separate from product AI runtime)
└── .azuredevops/     # CI/CD pipelines and PR templates
```

### Data & Tenancy (Three Alembic Lines)

- **`control_plane`** — shared database for tenant registry, clusters, hosts, lifecycle, and transitional identity/billing/staff tables protected by row-level security (RLS).
- **`platform`** — shared database for jobs, `tenant_work_item`, platform events, and website leads.
- **`tenant`** — dedicated database per tenant for all tenant-owned data (`sales_*`, profiles, branches, tenant outbox). The database itself is the isolation boundary.

Migrations never run on host startup. They are executed at release time via `connect-migrate control-plane`, `platform`, then `fleet`.

---

## Backend Modules & Hosts

### Process Entry Points (`backend/src/connect/hosts/`)

| Host | CLI Script | Responsibility |
| --- | --- | --- |
| `api` | `connect-api` | Main FastAPI REST API |
| `bff` | `connect-bff` | Backend-for-Frontend (OIDC login/consent/logout via Ory Hydra) |
| `intelligence` | `connect-intelligence` | AI / intelligence service host |
| `workflow_worker` | `connect-workflow-worker` | Asynchronous workflow execution worker |
| `continuous_worker` | `connect-continuous-worker` | Continuous background processing / outbox worker |
| `scheduler` | `connect-scheduler` | Scheduled jobs and periodic triggers |
| `hl7_listener` | `connect-hl7-listener` | HL7 healthcare message ingestion listener |
| `migrate` | `connect-migrate` | Release-time Alembic migration runner |
| `load` | `connect-load` | Load generation / benchmarking tool |

### Business Modules (`backend/src/connect/modules/`)

`billing`, `chat`, `compliance`, `concierge`, `contacts`, `coverage`, `crm`, `directory`, `documents`, `identity`, `importing`, `intake`, `integrations`, `inventory`, `knowledge`, `loader`, `messaging`, `orders`, `outreach`, `payables`, `plans`, `portal`, `reference`, `reporting`, `resupply`, `rules`, `scheduling`, `tenants`, `workflows`, `workqueue`.

### Frontend Workspace (`ui/`)

- **Apps (`ui/apps/`):**
  - `marketing-web` — public marketing site and website concierge chat
  - `main-web` — client sign-in and `/app` workspace (authenticated via BFF)
  - `admin-web` — internal staff portal (`/admin`)
  - `mobile` — mobile application (Expo)
- **Shared Packages (`ui/packages/`):** `api-client`, `api-contracts`, `auth-core`, `cache-policy`, `config`, `data-grid`, `design-tokens`, `forms`, `permissions`, `route-manifest`, `telemetry`, `ui-web`, `utilities`.

---

## Full Tech Stack

### Backend & API
- **Language:** Python 3.14 (`uv` workspace)
- **Web Framework:** FastAPI, Uvicorn, Gunicorn (`uvicorn-worker` on Linux)
- **Validation & Settings:** Pydantic / `pydantic-settings`
- **HTTP Client:** `httpx` (async)
- **Document & File Processing:** `openpyxl`, `xlrd`, `pypdf`, `pypdfium2`, `python-docx`, `pillow`
- **Logging & Observability:** `structlog` (with redaction processor), OpenTelemetry (API, SDK, OTLP gRPC exporter, FastAPI/HTTPX/asyncpg instrumentation), Sentry (`sentry-sdk`)

### Frontend & Mobile
- **Runtime & Package Manager:** Node.js `>=22.18`, `pnpm@10.20.0`
- **Apps:** Web apps (Vite/TypeScript) + Mobile (Expo)
- **Code Quality & Testing:** Prettier, ESLint, TypeScript typechecking, Playwright (`@connect/ui-tests`)
- **Contract Generation:** `@connect/api-contracts`, `@connect/permissions`, `@connect/design-tokens`

### Data, Storage & Messaging
- **Database:** PostgreSQL 18 with `pgvector` (via PgBouncer in Azure)
- **ORM / Drivers:** SQLAlchemy 2.0 (async), `asyncpg`, `psycopg[binary]`
- **Migrations:** Alembic (3 independent lines)
- **Cache:** Valkey / Azure Managed Redis (`redis`)
- **Object Storage:** Azure Blob Storage (`azure-storage-blob[aio]`), Azurite (local), optional S3/MinIO (`boto3`)
- **Optional Broker:** RabbitMQ 4.2 (ADR-005)
- **Email (local):** Mailpit; integrations for SMTP, Microsoft Graph, Google, AWS SES

### Identity, Auth & Security
- **OIDC / OAuth2:** Ory Hydra v26.2.0 (local profile)
- **Auth & Crypto:** PyJWT (`pyjwt[crypto]`), `argon2-cffi`, `cryptography`, `webauthn`, `signxml` (SAML SSO)
- **Secrets:** Azure Key Vault (`azure-keyvault-secrets`, `azure-identity`)
- **Malware Scanning:** ClamAV (optional Docker profile)
- **Bot Protection:** Cloudflare Turnstile (with fake adapter for local)

### AI & LLM Providers
- **GroqCloud** (OpenAI-compatible REST API via `httpx` — see [Groq section](#groq-tools-models--integrations))
- **Azure OpenAI** (primary provider for `stage`/`prod` and workloads containing patient data/PHI, plus embeddings)
- **Anthropic Claude** (`anthropic>=1.1,<2`)

### Infrastructure, Cloud & DevOps
- **Cloud:** Microsoft Azure (AKS, PostgreSQL Flexible Server 18, Azure Managed Redis, Blob Storage, Key Vault)
- **IaC:** OpenTofu (`infrastructure/providers/azure`)
- **GitOps & Kubernetes:** Kustomize, Argo CD, Kyverno policies (`deploy/`)
- **Containers:** Docker & Docker Compose
- **CI/CD:** Azure DevOps Pipelines (`azure-pipelines.yml`)

### Quality & Testing Tools
- **Linting & Formatting:** Ruff (`ruff check`, `ruff format`)
- **Type Checking:** Pyright (strict mode)
- **Architecture Enforcement:** `import-linter` (enforces domain/application/infrastructure layer boundaries and module isolation in `pyproject.toml`)
- **Testing:** `pytest`, `pytest-asyncio`, Testcontainers (`testcontainers[postgres]`), Playwright

---

## Groq Tools, Models & Integrations

Groq is integrated via an OpenAI-compatible HTTP adapter in `backend/src/connect/integrations/llm/groq/client.py` (no third-party Groq SDK required; uses `httpx` directly with strict error/log redaction).

> **Important Policy (`backend/src/connect/composition/ai/wiring.py`):**
> Groq is enabled **only for `CONNECT_ENV=local`** (synthetic data / local import testing and website concierge opt-in). Workloads that may contain real patient data (PHI) in `stage`/`prod` route to **Azure OpenAI**.

### Implemented Adapters (`backend/src/connect/integrations/llm/groq/client.py`)

1. **`GroqLanguageModel`** (conforms to `connect.integrations.ports.LanguageModel`)
   - **Chat Completions** (`POST /openai/v1/chat/completions`)
   - **Multimodal Vision / OCR** via base64 `image_url` data URIs
   - **JSON Mode** (`response_format: {"type": "json_object"}`)
   - **Tool / Function Calling** (`tools` + `tool_choice: "auto"`)
   - **Token Usage Metering** (input, output, cached tokens) wired through `composition/ai/wiring.py`
2. **`GroqPlatformClient`**
   - **Models API** (`GET /openai/v1/models`)
   - **Audio API** (Speech-to-Text, Translation, Text-to-Speech)
   - **Files API**
   - **Batches API**

### Models & Default Configuration (`backend/src/connect/platform/config/settings.py`)

| Setting Env Var | Default Model ID | Purpose |
| --- | --- | --- |
| `CONNECT_GROQ_API_KEY` (alias `GROQ_API_KEY`) | — | GroqCloud Bearer token (never committed; Key Vault in Azure) |
| `groq_base_url` | `https://api.groq.com/openai/v1` | GroqCloud OpenAI-compatible endpoint |
| `groq_model` | `openai/gpt-oss-120b` | Primary text, reasoning, JSON mode, tool calling, intake/outreach/concierge |
| `groq_vision_model` | `qwen/qwen3.8-27b` | Universal File Import Vision OCR (scanned PDFs, faxes, images) |
| `groq_audio_model` | `whisper-large-v3-turbo` | Speech-to-Text (fast voice intake & call transcription) |
| `groq_tts_model` | `canopylabs/orpheus-v1-english` | Text-to-Speech (voice concierge / outbound voice) |

### Additional Models Documented in Reference (`AIDocs/architecture/groq-api-reference.md`)

| Model ID | Modality | Intended Use Case |
| --- | --- | --- |
| `openai/gpt-oss-20b` | Text + Fast Reasoning + JSON | Low-latency classification, column mapping, quick drafts |
| `llama-3.3-70b-versatile` | Text + Tools + JSON | Enterprise alternative for text/outreach/concierge |
| `llama-3.1-8b-instant` | Text | Ultra-fast lightweight routing/triage |
| `whisper-large-v3` | Speech-to-Text (STT) | High-accuracy medical/multilingual call transcription |
| `meta-models/muse-spark-open` | Vision + Reasoning | High-complexity multi-page fax/document Vision OCR |
| `meta-llama/llama-prompt-guard-2-86m` | Prompt-Injection Guard | Website concierge & untrusted file prompt-injection screening |
| `openai/gpt-oss-safeguard-20b` | Safety Classifier | Content & policy safety checks |

> Note: Groq does not host text embeddings (`POST /embeddings`). Copilot vector embeddings use Azure OpenAI or keyword search.

### Where Groq Is Wired
- `backend/src/connect/composition/ai/wiring.py` — `groq_model(...)` metered factory & provider selection
- `backend/src/connect/composition/importing/wiring.py` — Vision OCR (`groq_vision_model`) & extraction (`groq_model`) for local Universal File Import testing
- `scripts/dev/run_importing...` — Local import engine test scripts

---

## Local Development

### Using Make (Linux/macOS)
```bash
make bootstrap
make dev
```

### Windows (PowerShell without `make`)
```powershell
powershell -File scripts/setup/bootstrap.ps1
docker compose up -d
uv run connect-migrate control-plane
uv run connect-migrate platform
uv run connect-migrate fleet
uv run connect-api
```

- Copy variable names from `.env.example` into an untracked `.env` file (never commit secrets).
- Local auth bypass works **only** when `CONNECT_ENV=local` and `CONNECT_AUTH_DEV_BYPASS=true`.
- Default endpoints:
  - API: <http://localhost:8000>
  - Web dev server (`pnpm dev`): <http://localhost:5173>
  - Mailpit UI: <http://localhost:8025>
  - Azurite Blob: `localhost:10000`
  - Valkey (Redis): `localhost:6379`

---

## Docker Compose Profiles

| Profile | Adds |
| --- | --- |
| `hydra` | Ory Hydra v26.2.0 on `4444`/`4445` (login/consent/logout via BFF on `localhost:8010`) |
| `intelligence` | Intelligence host on `8020` |
| `clamav` | ClamAV on `3310` |
| `rabbitmq` | RabbitMQ 4.2 (optional broker, ADR-005) |
| `s3` | MinIO on `9000` for the S3 adapter |
| `full` | All backend hosts (`api` 8000, `bff` 8010), migrations, Hydra, and the 3 web apps on `8100–8102` |

```powershell
docker compose --profile hydra up -d
docker compose --profile full up -d --build
```

With `--profile full`:
- Client app: <http://localhost:8101> (verification emails appear in Mailpit at <http://localhost:8025>)
- Staff portal: <http://localhost:8102>

---

## Deployment & Infrastructure

Production runs on Azure (AKS, PostgreSQL Flexible Server 18 with PgBouncer, Azure Managed Redis, Blob Storage, Key Vault). Merges to `main` build and sign images per host and web app, run control-plane and platform migrations, and roll out via Argo CD (`stage` → manual approval → `prod`).

See:
- `AIDocs/operations/README.md` — release flow & runbooks
- `deploy/README.md` — Kubernetes / Kustomize / Argo CD layout
- `infrastructure/providers/azure/README.md` — OpenTofu provisioning
- `AIDocs/architecture/groq-api-reference.md` — detailed Groq API examples & limits

---

## Checks & Testing

```bash
# Backend checks (from repo root)
uv run ruff check backend scripts
uv run ruff format --check backend scripts
uv run pyright
uv run lint-imports
uv run pytest

# OpenAPI contract export
uv run python scripts/build/export_openapi.py

# Frontend verification
pnpm run verify:ui
```

Database tests require `CONNECT_TEST_DATABASE_URL` (pointing to a throwaway PostgreSQL server) or Docker for Testcontainers. On Windows without Docker:

```powershell
.\scripts\setup\test-db.ps1 start
$env:CONNECT_TEST_DATABASE_URL = (.\scripts\setup\test-db.ps1 url)
uv run pytest
```
