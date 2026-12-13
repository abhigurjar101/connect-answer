---
name: add-migration
description: Adds an Alembic revision to the right Connect Answer database line (control_plane, platform or tenant) - forward-only, released revisions immutable, row-level security only on control-plane transitional tables, migration tests. Use whenever a change needs a new table, column, index, constraint or data fix in PostgreSQL. Always red lane.
---

# Add a migration

Read `database/README.md` first. This work is **red**: get the user's approval of the schema change before writing it.

## 1. Pick the line

| Data | Line | Row-level security |
|---|---|---|
| Tenant registry, clusters, hosts, lifecycle; transitional people, memberships, billing, staff tables | `database/control_plane/migrations` | keep it on transitional tables (D20) |
| Jobs, `tenant_work_item`, platform events and outbox, website leads | `database/platform/migrations` | none |
| Anything a tenant owns | `database/tenant/migrations` | none: the database is the boundary |

Never put tenant-owned rows in a shared database.

## 2. Write the revision

- Generate it with the line's Alembic config; copy the naming of the latest revision in that line.
- `downgrade()` raises: production is forward-only (ADR-007). Recovery is a restore.
- Never edit a revision that exists on `origin/main` or `origin/master`. Add a new one.
- Additive first: new nullable column, backfill, then constrain in a later release. No renames or drops of columns code still reads.
- Personal data in a new column: decide with the user whether it is sealed (field encryption, D38) and whether it may be logged (it may not).
- Tenant roles (`t_{key}_app`, `_worker`, `_ro`) need grants for new tables; follow the latest revision that added a table.

## 3. Test

- Start a test database (`scripts/setup/test-db.ps1 start`), set `CONNECT_TEST_DATABASE_URL`.
- `uv run --frozen pytest -m migration` (up from scratch and from the previous release).
- `bash scripts/compliance/check-migrations-immutable.sh`.
- Add or extend an integration test that uses the new table through `get_databases(settings).tenant(tenant_id)`.
- Run the `verify` skill.

## 4. Release note

In the PR, under Rollback plan: the release order (`connect-migrate control-plane`, `platform`, then `fleet`) and how the code behaves before and after the migration runs.
