# Add a module

1. Create `backend/src/connect/modules/<name>` with `domain`, `application`, `infrastructure`, `api`, and `tests`.
2. Keep the domain free of framework imports.
3. Add the import-linter contracts for the new packages.
4. Add an Alembic revision for its tables through the `add-migration` skill (tenant line for tenant-owned rows; tenant databases have no row-level security).
5. Wire it in `backend/src/connect/composition/<name>/wiring.py`: build its services and give its ports the modules that answer them. The hosts call that; nothing goes flat in `hosts/`, and the module itself imports no other module.
6. Add a folder under `ui/apps/<app>/src/features` when the module has a screen (client screens in `main-web`, staff screens in `admin-web`, public pages in `marketing-web`), with a `routes.ts` manifest.
7. Write the module note in `AIDocs/04-Modules`.
