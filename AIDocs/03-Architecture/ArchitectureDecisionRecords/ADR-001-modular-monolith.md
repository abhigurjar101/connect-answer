# ADR-001: Modular monolith

## Status

Accepted

## Decision

Connect Answer is one deployable codebase with module boundaries enforced by import contracts. Render runs an API process, an outbox worker, and a scheduler. Events move through a transactional outbox. A separate workflow engine is not part of this system.

The browser client is one Vite application. Clients use `/app`. Staff use `/admin`.

Azure is used for Entra ID staff sign-in. Object storage and email use AWS. The database is PostgreSQL with row-level security.

## Consequences

New business behavior is a module under `backend/src/connect/modules`, created when its first use case starts. Only `tenants` exists in the skeleton.
