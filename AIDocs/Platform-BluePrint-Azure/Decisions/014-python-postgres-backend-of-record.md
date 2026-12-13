# 014 — Python + PostgreSQL backend of record

**Status: Decided** (2026-11-17).

## Context

The Next Gen base platform was implemented first on .NET + SQL Server. The team now replaces that backend of record with **Python + PostgreSQL**, while keeping the React `ui/` portals and mobile app as the frontend of record. The existing .NET tree remains **reference-only** evidence for patterns and parity; it is not the implementation target for new base infra.

## Decision

1. **Backend of record:** Python (FastAPI-centered modular platform).
2. **Database of record:** PostgreSQL 16+, **database-per-tenant**, plus one Platform database for shared operational stores (schedulers, platform version).
3. **Frontend of record:** unchanged — `ui/` React web + Expo mobile ([002](./002-frontend-location-and-stack.md)).
4. **Blueprint home:** `AIDocs/PythonPlatform/` describes the full portable architecture and the Python target stack so the base infra can be built in one pass without rediscovering stages.
5. **RBAC catalog for the Python base:** `auth_feature` → `auth_functionality` (1:N), grants on `role_permission` / `user_permission` with access levels Deny/Read/Write — see [authorization-schema.md](../Features/Identity/authorization-schema.md) and [09-security-and-rbac.md](../PythonPlatform/09-security-and-rbac.md).
6. **Intelligence:** OCR/ML packages live inside the Python platform (worker process or in-tree package). There is no .NET↔Python SoR bridge. Prompts, OCR text, completions, OTP codes, and tokens are never written to logs, traces, metrics, cache keys, message or job payloads, audit detail, error bodies, or AI requests; AI responses carry **metadata only**. Regulated domain data — including patient identifiers — legitimately lives in the tenant database under the classification rules in [19-data-protection-and-compliance.md](../PythonPlatform/19-data-protection-and-compliance.md); the prohibition is about where data leaks, not about whether the product may store it.

## Consequences

- New base infra work follows `AIDocs/PythonPlatform/`, not `src/` .NET hosts.
- SQL Server DACPAC / SSDT / EF Core SQL Server providers are not the target; Alembic + PostgreSQL DDL are.
- Decisions that assumed .NET as SoR for business transactions ([012](./012-python-intelligence-platform.md) ownership split) are **superseded for ownership**: business SoR, identity, tenancy, RBAC, outbox, and job state are Python. Decision 012’s rule that ML/OCR engines stay in Python libraries remains.
- **ADR [013](./013-hybrid-guid-keys.md) does not carry over.** Its hybrid GUID + `BIGINT IDENTITY` pattern existed to work around a SQL Server-specific problem: random GUIDs fragment a *maintained clustered index*, so a sequential surrogate was added to give rows physical insert order. PostgreSQL has no maintained clustered index — heap tuples are appended in insert order, and `CLUSTER` is a one-time exclusive rewrite that is not kept up to date. The workaround therefore solves nothing here and costs a column, an index, and a second identity per table.
  - PostgreSQL form: `UUID` v7 primary key (already time-ordered, so inserts are naturally local) plus a **BRIN** index on the time column for append-heavy tables, and declarative monthly range partitioning on the hottest ones so retention is `DETACH` rather than a mass `DELETE`.
  - A monotonic `seq` survives only where a strict cursor is genuinely required — outbox dispatch and change-data capture — not as a blanket rule. Details: [05 §2](../PythonPlatform/05-data-model-and-schema.md).

## Rejected

- Keeping .NET as an active parallel backend of record.
- Shared-schema or shared-table multi-tenancy for v1 of the Python base.
- Rewriting `ui/` as part of the backend cutover.
