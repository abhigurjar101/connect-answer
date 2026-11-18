# Security model

Staff authenticate with Entra ID access tokens that include the `Staff` role. Further app roles (`Staff.Admin`, `Staff.SuperAdmin`, `Staff.Support`, `Staff.Billing`) decide what a staff member may do: `connect/platform/security/permissions.py`. Every staff change is written to an append-only audit log. Clients sign in with an email address and a password and hold a session cookie (`AIDocs/04-Modules/identity/README.md`). Local development can send principal headers only when `CONNECT_ENV=local` and `CONNECT_AUTH_DEV_BYPASS=true`.

The API resolves the principal, then sets transaction-local database settings. Row-level security uses those settings. The browser does not choose the database role, and a client's tenant list comes from the database on every request, never from the browser.

A state-changing request that relies on the session cookie must carry an `Origin` listed in `CONNECT_CORS_ORIGINS`. The web app and the API must share a registrable domain, or the browser does not send the cookie.

The application role must be `NOSUPERUSER` and `NOBYPASSRLS`. `/health/ready` reports when the connected role can bypass row-level security.

PHI stays in the database and in approved stores. Logs run through redaction. The repository rejects SSN-shaped numbers via `scripts/compliance/check-no-phi.sh`.
