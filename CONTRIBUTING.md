# Contributing

Open a pull request with the template in `.azuredevops/pull_request_template.md`. Link the ADR when the change alters a boundary, and include a rollback note.

Run `make lint` and `make test` before asking for review. Regenerate `contracts/openapi.json` when the HTTP API changes.

Shipped Alembic revisions stay immutable. Add a new revision instead of editing one that has been applied.

Keep real patient, customer, and credential data out of the repository. Seed data and tests use synthetic identifiers.

Review ownership for auth, tenancy, migrations, and security policy is listed in `AIDocs/10-EngineeringStandards/code-reviewers.md`.
