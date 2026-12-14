# Database

PostgreSQL 18 is the system of record, one database per tenant (ADR-002). There are three
independent Alembic lines, each with its own `alembic_version` table:

| Line | Databases | Holds | Row-level security |
|---|---|---|---|
| `control_plane/` | one shared (`connect_control`) | tenant registry (`tenants`), `tenant_cluster`, `tenant_host`, `tenant_operation`, `tenant_lifecycle_event`; until the identity move: people, memberships, invitations, billing, staff audit and alerts | kept on the transitional tables (decision D20) |
| `platform/` | one shared (`connect_platform`) | job store, `tenant_work_item`, dead letters, platform outbox, website leads and calls | none |
| `tenant/` | one per tenant (`t_{key}`) | every tenant-owned table (`sales_*`, profiles, branches, onboarding choices), the tenant's outbox, idempotency records | none: the database is the boundary |

Each line's first revision is a baseline split from the former shared database at revision
`20261118_0021` (`*/schema/baseline.sql`). Production migrations are forward-only (ADR-007):
`downgrade()` raises; recovery is a restore.

## Running migrations

Never on host start. Per release, in order:

```
connect-migrate control-plane     # before the hosts roll out
connect-migrate platform          # before the hosts roll out
connect-migrate fleet             # after the rollout: every tenant, sequentially, canary first
```

`connect-migrate provision` creates databases for tenants waiting for one (the worker also does
this continuously). Locally, `connect-migrate bootstrap-local` creates the roles and the two shared
databases on the PostgreSQL 18 server (port 5418), with a superuser URL in
`CONNECT_BOOTSTRAP_SUPERUSER_URL`.

## Roles

- Shared databases: `connect` owns the tables and runs migrations; `connect_app` (`NOSUPERUSER`,
  `NOBYPASSRLS`) is what the hosts use; `connect_provisioner` (`CREATEDB`, `CREATEROLE`) creates
  tenant databases and roles on the cluster's direct address.
- Each tenant database: `t_{key}_migrate` (owner, runs the tenant line), `t_{key}_app` (API),
  `t_{key}_worker` (background work, longer timeouts), `t_{key}_ro` (read-only). Passwords live
  in the secret store under `tenants/{key}/db/{role}`; the registry stores only that reference.
  Role timeouts are set per database (blueprint 17 §3.2) by the provisioner and the fleet runner.

## The former single line

Before the move to a database per tenant there was one Alembic line (`database/migrations`,
SQL under `database/connect`) and a one-time copy script
(`scripts/database/split_shared_database.py`). The data was moved and they were removed on
14 Dec 2026; git history keeps them. `backend/alembic.ini` names the three lines; there is
no default line, so a bare `alembic upgrade head` refuses to run.

## Seed data

Seed data is synthetic and lives in each line's `seed_data/`. Load it only in local
development.
