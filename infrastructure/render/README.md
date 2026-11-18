# Render services

`render.yaml` defines the API, the worker, the scheduler, the static web app, and Postgres.

## Database roles

Create a restricted database role named `connect_app` with `NOSUPERUSER NOBYPASSRLS` before production traffic. Then run `database/connect/security/grants.sql` as the owner.

`CONNECT_DATABASE_URL` is marked `sync: false` on the API, the worker, and the scheduler. Render asks for its value. Enter the `connect_app` connection string on all three. Do not paste the owner string there.

`CONNECT_DATABASE_MIGRATION_URL` is the owner string and is set on the API only. Alembic uses it. The image does not run migrations on start, so run `alembic upgrade head` as a deploy step.

`/health` is the process liveness check. `/health/ready` fails when the connected role can bypass row-level security.

## Worker

The worker delivers queued outbox events, including email. Give it the same `CONNECT_EMAIL_FROM` and `CONNECT_GRAPH_*` values as the API. Without them it falls back to SMTP, which is not set up in production, and queued emails fail and retry.

Set `CONNECT_WEB_BASE_URL` on the worker to the public address of the web app, with no trailing path. The links in verification and password reset emails start with it. If it is left at its default, those links point at `localhost` and no customer can verify.

A delivery that keeps failing is retried up to `CONNECT_OUTBOX_MAX_ATTEMPTS` times (default 8), then marked failed. To see failed rows:

`select id, event_type, attempts, failed_at from messaging_outbox where failed_at is not null;`

## Other settings

Set `CONNECT_CORS_ORIGINS` to the static site origin. Leave `CONNECT_AUTH_DEV_BYPASS` unset in every deployed environment.
