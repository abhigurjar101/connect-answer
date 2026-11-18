# Add a module

1. Create `backend/src/connect/modules/<name>` with `domain`, `application`, `infrastructure`, `api`, and `tests`.
2. Keep the domain free of framework imports.
3. Add the import-linter contracts for the new packages.
4. Add an Alembic revision for tables, including row-level security when the rows are tenant-owned.
5. Add a folder under `ui/apps/<app>/src/features` when the module has a screen (client screens in `main-web`, staff screens in `admin-web`, public pages in `marketing-web`), with a `routes.ts` manifest.
6. Write the module note in `AIDocs/04-Modules`.
