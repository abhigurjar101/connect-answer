# Security model

Staff authenticate with Entra ID access tokens that include the `Staff` role. Clients authenticate through the client login port. Local development can send principal headers only when `CONNECT_ENV=local` and `CONNECT_AUTH_DEV_BYPASS=true`.

The API resolves the principal, then sets transaction-local database settings. Row-level security uses those settings. The browser does not choose the database role.

The application role must be `NOSUPERUSER` and `NOBYPASSRLS`. `/health/ready` reports when the connected role can bypass row-level security.

PHI stays in the database and in approved stores. Logs run through redaction. The repository rejects SSN-shaped numbers via `scripts/compliance/check-no-phi.sh`.
