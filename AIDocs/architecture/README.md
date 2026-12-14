# Architecture

| File | What |
|---|---|
| [blueprint-adoption.md](blueprint-adoption.md) | How this repository adopts the platform blueprint: changes, order of work, decisions D1–D43, status |
| [adr/ADR-001-modular-monolith.md](adr/ADR-001-modular-monolith.md) | Repository ADR: one modular monolith |
| [adr/ADR-002-accounts-and-tenancy.md](adr/ADR-002-accounts-and-tenancy.md) | Repository ADR: accounts and tenancy |
| [database.md](database.md) | Database model (also `database/README.md`) |
| [security.md](security.md) | Security model |

The blueprint itself is in [../blueprint/](../blueprint/README.md). By topic:

- System shape, hosts and modules: `AGENTS.md`, blueprint chapters 01 and 08, `backend/src/connect/modules/README.md`.
- Frontend: `ui/` (four apps, shared packages), blueprint chapters 11–14.
- API contracts: exported to `contracts/openapi.json`. Event names start in `connect.platform.messaging.contracts`.
