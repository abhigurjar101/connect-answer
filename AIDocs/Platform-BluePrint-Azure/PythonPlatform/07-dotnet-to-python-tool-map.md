# .NET → Python tool map (personal reference)

**Not part of the indexed Python blueprint.** Do not treat this file as an implementation driver. Indexed docs (`01`–`06`, `08`–`10`, README) are authoritative for building the Python base.

Purpose: personal cheat-sheet mapping what the .NET tree used to candidate Python libraries, plus Python-native strengths.

---

## 1. Hosts and application framework

| .NET | Python candidate |
|---|---|
| ASP.NET Core | FastAPI + Uvicorn / Hypercorn |
| Minimal hosting / Generic Host | Dedicated process `main` per host package |
| `IServiceCollection` DI | FastAPI `Depends` + composition functions / `dishka` / `lagom` (prefer simple composition modules) |
| `IOptions<T>` / `IConfiguration` | `pydantic-settings` + env/YAML |
| `IHostedService` | lifespan hooks + worker host loops |
| Kestrel | Uvicorn |
| YARP / BFF | Dedicated FastAPI Bff or `httpx`-based proxy routes |

---

## 2. Data and persistence

| .NET | Python candidate |
|---|---|
| EF Core | SQLAlchemy 2.0 (async) |
| EF migrations / DACPAC | Alembic (+ optional canonical SQL under `db/postgres`) |
| SQL Server | PostgreSQL 16+ |
| `Microsoft.Data.SqlClient` | `asyncpg` |
| Dapper-style raw SQL | SQLAlchemy `text()` / Core with bound params |
| Stored procedures | Postgres functions; call via SQLAlchemy |
| SQLite test double | Postgres testcontainers **or** SQLite only where dialect-safe |
| Mongo adapter | `motor` / `pymongo` (optional later) |
| `IRepositoryWrapper` / UoW | Protocol + SQLAlchemy `AsyncSession` scoped UoW |
| Hybrid GUID `seq` clustering | `BIGSERIAL`/`IDENTITY` + BRIN (see data-model doc) |

---

## 3. Security and identity

| .NET | Python candidate |
|---|---|
| OpenIddict | Authlib (OIDC/OAuth2) + custom grant handlers |
| ASP.NET Identity password hasher | `argon2-cffi` (or passlib[argon2]) |
| JWT bearer | Authlib / PyJWT validation middleware |
| `[Permission]` | FastAPI dependency / decorator `@permission` |
| Data Protection / Key Vault certs | `cryptography` + cloud KMS/Key Vault SDKs |
| WebAuthn | `webauthn` |
| TOTP | `pyotp` |
| Bcrypt (if any) | Prefer argon2 for new hashes |

---

## 4. Messaging, jobs, workflow

| .NET | Python candidate |
|---|---|
| Wolverine | Outbox table + `aio-pika` consumers |
| RabbitMQ client | `aio-pika` |
| Quartz.NET | Taskiq scheduler / APScheduler / Celery Beat |
| SQL clustered Quartz | Postgres job store / Redis broker (Production durable) |
| In-process workflow + SQL lease | Port lease model in Python services |
| Durable Task | Not default — keep leased SQL workflow |

---

## 5. HTTP, validation, mapping

| .NET | Python candidate |
|---|---|
| FluentValidation | Pydantic v2 (+ optionally `pydantic` validators) |
| Mapperly / AutoMapper | Explicit Pydantic models / small mapper functions |
| `HttpClient` + Polly | `httpx` + `tenacity` |
| API versioning | FastAPI routers `/api/v1` |
| Scalar / Swashbuckle | FastAPI OpenAPI + Scalar/Swagger UI (Dev) |
| `ApiResponse<T>` | Shared Pydantic envelope |

---

## 6. Cache, storage, realtime

| .NET | Python candidate |
|---|---|
| HybridCache | `cashews` or custom L1 + `redis.asyncio` |
| Valkey/Redis | redis-py asyncio |
| `IDistributedLock` | Redis locks / `redis-py` lock |
| Azure Blob SDK | `aioboto3` / Azure SDK for Python (adapter private) |
| Local file storage | `pathlib` + tenant key rules |
| SignalR | FastAPI WebSocket / `python-socketio` + Redis backplane |

---

## 7. Communication

| .NET | Python candidate |
|---|---|
| MailKit | `aiosmtplib` / `email-validator` |
| Twilio REST Integration | Official `twilio` SDK inside Integration adapter |

---

## 8. Observability and ops

| .NET | Python candidate |
|---|---|
| OpenTelemetry .NET | OpenTelemetry Python |
| Serilog-style structured logs | `structlog` |
| Health checks | Custom `/health/live` + `/health/ready` |
| Rate limiting middleware | SlowAPI / custom token bucket |
| NuGet audit / SBOM | `pip-audit` / `uv` + CycloneDX tools |

---

## 9. Testing and quality

| .NET | Python candidate |
|---|---|
| xUnit v3 | pytest |
| FluentAssertions style | plain assert / `pytest` helpers |
| Architecture.Tests | import-linter / grimp |
| Testcontainers | `pytest-testcontainers` / testcontainers-python |
| Moq / NSubstitute | pytest monkeypatch / `unittest.mock` |
| Coverlet | pytest-cov |
| EditorConfig + analyzers | ruff + mypy |

---

## 10. Packaging and repo tooling

| .NET | Python candidate |
|---|---|
| `.sln` / `Directory.Packages.props` | `uv` workspace + `pyproject.toml` |
| `dotnet new` / `new-module.ps1` | `tools/new-module` cookiecutter/copier |
| `dotnet build/test` | `uv run pytest` |
| Docker multi-stage SDK | Python slim + uv sync --frozen |

---

## 11. Intelligence (already Python)

| Capability | Library (keep/extend) |
|---|---|
| OCR | RapidOCR |
| PDF | PyMuPDF |
| Embeddings | FastEmbed |
| Barcode | existing `app/barcode` stack |
| Classify/extract | in-tree packages |
| Metrics CER/WER | ai-lab tooling |

---

## 12. Python-only (or Python-strong) advantages

Use behind worker/module boundaries; do not bypass platform rules:

1. Mature OCR/vision/PDF stack in one language as the SoR platform.  
2. pandas / polars for heavy report materialization jobs.  
3. scikit-learn / light local models for classify experiments.  
4. SymPy / scientific libs if validation rules need them (rare).  
5. Rich document layout ecosystems (pdfminer.six, camelot — evaluate per need).  
6. Fast iteration notebooks for intelligence lab (never production SoR).  
7. Pydantic as single validation+schema+OpenAPI source.  
8. `uv` speed for CI installs.  
9. Natural fit for RAG prototypes with local embeddings.  
10. Typo/quality NLP helpers for search ranking experiments (metadata/scores only on wire).

---

## 13. Things not to cargo-cult

| Temptation | Prefer |
|---|---|
| Django Admin as product admin | Build admin-web against APIs |
| Celery if Taskiq suffices | Pick one job stack; document it in stack doc |
| Mongo as primary SoR | Postgres |
| RLS instead of DB-per-tenant | Keep DB-per-tenant for v1 |
| Storing OCR text because “it’s easy in Python” | Metadata only |

---

_End of personal reference map._
