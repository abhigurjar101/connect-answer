# Running the Classic UI on localhost

This branch (`classic-ui-port`) holds only the Classic UI (the old screens rebuilt in React,
`ui/apps/main-web/src/classic`) and the backend it calls. Read `ui/apps/main-web/src/classic/README.md`
for how the Classic UI is built. Nothing here is pushed anywhere.

## Use new databases

This branch has fewer migrations than the Intake branch (the migrations of Scribe, Connect
Intelligence, Alex, the studio employees and the rule bench are not here). A database that
the other branch already migrated holds revisions this branch does not know, and Alembic
stops with "Can't locate revision". Always start this branch on new, empty databases (the
steps below make them). Do not run these steps against the databases your other branch uses.

Needs: PostgreSQL on localhost (Docker Compose `docker compose up -d postgres`, or your local
server), `uv`, Node with corepack.

## Quick way: no sign-in servers (Hydra, BFF)

The UI signs in through the BFF. For a quick look, a small local stand-in answers the session
calls and forwards the rest to the API with the API's local dev-bypass headers
(`CONNECT_ENV=local` and `CONNECT_AUTH_DEV_BYPASS=true`; the API refuses the bypass anywhere
else). Ports below avoid 8000, 8010, 4174 and 4444.

```powershell
# 1. once: install
uv sync --all-packages --all-groups
cd ui; corepack pnpm install --frozen-lockfile; cd ..

# 2. new databases with one synthetic organization and its owner.
#    Default server is postgresql://connect:connect@127.0.0.1:5432; pass --server for another.
uv run python tools/classic-local/seed_local.py --prefix classic
#    writes .local/classic-local.env (not committed)

# 3. the API on 8101
Get-Content .local/classic-local.env | ForEach-Object { $k,$v = $_ -split '=',2; Set-Item "env:$k" $v }
uv run connect-api

# 4. in a second terminal: the local sign-in stand-in on 8111
node tools/classic-local/local-bff.mjs 8111 8101 http://localhost:4184

# 5. in a third terminal: build the UI against it and preview it on 4184
cd ui/apps/main-web
$env:VITE_BFF_URL = "http://localhost:8111"
corepack pnpm exec vite build
corepack pnpm exec vite preview --port 4184 --strictPort --host localhost
```

Open <http://localhost:4184/app>. The first time, the page is the new look: switch **New look**
off in the header (it is saved as your choice) and you are in the Classic UI at
`/classic/dashboard/user`. The same switch takes you back. Or open
<http://localhost:4184/classic/dashboard/user> after the switch has been saved.

The Vite dev server (`vite` / `pnpm dev`) does not work from this folder because of the `%20`
in its name; use build plus preview as above. Rebuild after UI changes.

The seeded organization is empty: dashboards show zeros and grids are empty until records are
added in the screens or loaded with `connect-load`. Mail, voice, fax, eligibility and
clearinghouse screens show their "not connected" states: no outside service is wired in.

## With the real sign-in (Hydra and the BFF)

Follow the README's "Local work" section, but with new databases: set
`CONNECT_CONTROL_PLANE_DATABASE_URL`, `CONNECT_PLATFORM_DATABASE_URL` (and their
`..._MIGRATION_URL`) to new names, then

```powershell
uv run connect-migrate bootstrap-local
uv run connect-migrate control-plane
uv run connect-migrate platform
uv run connect-migrate cluster
docker compose --profile hydra up -d
uv run connect-api      # 8000
uv run connect-bff      # 8010
```

Build main-web with `VITE_BFF_URL=http://localhost:8010`, preview it, register an
organization in the sign-up pages (it is provisioned with `connect-migrate provision`), sign in,
switch **New look** off.

## Checks run on this branch

From the repository root: `uv run ruff check backend scripts`, `uv run ruff format --check backend scripts`,
`uv run pyright`, `uv run lint-imports`, `uv run pytest` (database tests need
`CONNECT_TEST_DATABASE_URL`). UI: `cd ui; corepack pnpm --filter @connect/main-web run typecheck`,
`... run lint`, `... run test`, `... build`.
