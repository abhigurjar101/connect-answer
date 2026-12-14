# Enterprise grid vendor

**Status: Decided.** Adapter-first remains mandatory; only the implementation vendor is frozen here. Maturity plan: [UIPlatform planning — EnterpriseDataGrid G1–G3](../Features/UIPlatform/planning.md#enterprisedatagrid-maturity-g1g3).

## Chosen

**TanStack Table + TanStack Virtual** behind `@nextgen-ui/data-grid` `EnterpriseDataGrid`.

Reasons after the Phase 3 dual-adapter POC on Sample notes:

- Fits the shadcn / Tailwind design system (headless, no second visual language)
- Already the default implementation on `/notes`
- Keeps features free of vendor imports; swap path stays the adapter package only

## Rejected for the platform default

- **PrimeReact DataTable** as the shipped implementation (POC comparison only; removed from the package)
- Features importing TanStack Table, PrimeReact, or AG Grid directly
- **AG Grid Enterprise** until OSS TanStack fails acceptance for a concrete product need
- Dual production vendors (e.g. Prime for “simple” grids and TanStack for “complex”)
- PrimeReact as a temporary platform default until TanStack “catches up”

## Incremental delivery

Build a production-ready server-driven CRUD grid first (G1). Add enterprise usability (G2) and advanced operations (G3) when real screens need them. Do not pause product work waiting for a full spreadsheet clone. Details and done-when lists: [planning.md](../Features/UIPlatform/planning.md#enterprisedatagrid-maturity-g1g3).

## Reopen rule

Reconsider the grid vendor only when a documented **P0** acceptance criterion in [19-acceptance-criteria-and-gates.md](../UIArchitecture/19-acceptance-criteria-and-gates.md) / [08-enterprise-data-grid.md](../UIArchitecture/08-enterprise-data-grid.md) cannot be met with the current TanStack implementation at an acceptable level of engineering effort or measured performance. Reproduce the gap in a representative proof of concept, compare viable alternatives (including AG Grid Enterprise), and document licensing and migration consequences before changing this decision. Do not reopen for hypothetical future complexity or for “faster chrome” alone.

## Unchanged

Server page/sort/filter allowlists, export-via-job UX, saved-view schema migration, and tenant isolation rules in [08-enterprise-data-grid.md](../UIArchitecture/08-enterprise-data-grid.md).
