# Frontend location and stack

**Status: Decided** for location and core stack. Grid vendor frozen in [005](./005-ui-enterprise-grid-vendor.md). Web BFF stays deferred per [004](./004-ui-browser-auth-phase2.md).

## Location

Chosen: `ui/` at the repository root (sibling of `src/`, `db/`, `tests/`, `deploy/`).

Rejected:

- `src/UI` or anything under `src/` — `src/` is the C# framework tree (`BuildingBlocks`, `Hosts`, `Modules`, `Integration`). Architecture tests and the .NET solution own that tree. Mixing a pnpm monorepo there confuses tooling and adopters.
- A separate sibling repository for v1 — cleaner CI boundaries, but worse for AI-assisted delivery and shared API contract iteration. Revisit only if release ownership splits.

`ui/` stays a pnpm workspace (not `.csproj` projects). **Observed:** `NextGenFramework.sln` / `.slnx` list `ui/` and `AIDocs/` as solution folders / solution items for IDE navigation (`tools/sync-solution-folders.ps1`). They are not built by `dotnet build`. Frontend verify: `tools/verify-ui.ps1` (also wired into `tools/verify-release.ps1` unless `NEXTGEN_SKIP_UI_VERIFY=1`).

## Stack

| Concern | Choice |
|---|---|
| Web | React 19 + TypeScript (strict) + Vite |
| Routing | React Router Data Mode (TanStack Router only if the POC proves a typed-route need) |
| Style | Tailwind CSS 4 + shadcn/ui approach + Lucide; **headless primitives:** Base UI under `@nextgen-ui/ui-web` ([010](./010-ui-component-ownership.md)) |
| Server state | TanStack Query |
| Forms | React Hook Form + Zod |
| Charts | Apache ECharts |
| API types | Generated TypeScript client from ASP.NET Core OpenAPI |
| Mobile | React Native + Expo in the same `ui/` workspace |
| Package manager | pnpm workspaces |
| Grid | Framework-owned `EnterpriseDataGrid` adapter; implementation **TanStack Table + Virtual** ([005](./005-ui-enterprise-grid-vendor.md)); AG Grid Enterprise only if OSS fails acceptance |
| Web auth session | OIDC Authorization Code + PKCE; BFF with HTTP-only cookies **Open** (recommended default for the POC) |

## Rejected as the primary UI platform

Blazor as the main portal stack. Next.js as the default for authenticated portals. Dual design systems (shadcn + MUI theme as co-primaries). Micro-frontends in v1.

## References

- Feature: [UIPlatform design](../Features/UIPlatform/design.md)
- Architecture index: [UIArchitecture/README.md](../UIArchitecture/README.md)
