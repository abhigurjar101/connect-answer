---
name: add-module
description: Adds a new Connect Answer business module (domain, application, infrastructure, api, tests), its import-linter contracts, tables, UI feature folder and module note. Use when a use case needs a module that does not exist under backend/src/connect/modules yet. Amber lane at least; red when it stores new personal data.
---

# Add a module

Follow `.ai/workflows/add-module.md` and `backend/src/connect/modules/README.md`. Add the module only when its first use case is being built; do not scaffold planned modules.

Factory additions:

1. Confirm with the user that no existing module owns this behaviour (list the closest two and why not).
2. Write the import-linter contracts in the root `pyproject.toml` first and run `uv run --frozen lint-imports` so the boundary exists before the code.
3. Tables go through the `add-migration` skill (tenant line unless the data is not tenant-owned).
4. New client routes declare permissions (`needs(code, level)`) and get a catalog entry.
5. Add the module to `AIDocs/04-Modules/<name>/` and, if it adds a red area (money, PHI exchange, identity), add its path to `[red]` in `.ai/factory/lanes.toml` in the same PR.
6. Run the `verify` skill; deliver through `deliver-change`.
