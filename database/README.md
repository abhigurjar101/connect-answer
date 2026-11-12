# Database

PostgreSQL is the system of record. Alembic in `migrations/` is the schema that runs. The `connect/` directory holds the SQL those migrations execute: functions, row-level security, grants, and the local application role.

`connect` is the database name used by local Docker Compose. Tables live in `public`. Helper functions live in the `connect` schema.

## Roles

- The migration role owns the tables.
- `connect_app` is `NOSUPERUSER` and `NOBYPASSRLS`. The API, worker, and scheduler use it.
- Create `connect_app` before `alembic upgrade` in a deployed environment, then run `connect/security/grants.sql` if the role did not exist during the first upgrade.

## Seed data

`seed_data/local_dev.sql` is synthetic. Load it only in local development, as the migration role.
