# Render services

`render.yaml` defines the API, the worker, the scheduler, the static web app, and Postgres.

Create a restricted database role named `connect_app` with `NOSUPERUSER NOBYPASSRLS` before production traffic. Point `CONNECT_DATABASE_URL` at that role. Point `CONNECT_DATABASE_MIGRATION_URL` at the owner role used by Alembic.

`/health` is the process liveness check. `/health/ready` fails when the connected role can bypass row-level security.

Set `CONNECT_CORS_ORIGINS` to the static site origin. Leave `CONNECT_AUTH_DEV_BYPASS` unset in every deployed environment.
