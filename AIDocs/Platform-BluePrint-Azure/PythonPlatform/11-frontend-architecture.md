# 11 — Frontend architecture (complete UI base)

**Status: Decided** for the full-stack blueprint (2026-11-17).  
This document makes the UI **first-class** in the infra pack so a **fresh repo** can scaffold portals without reading the historical .NET-era tree. Deep visual/history material remains under [UIArchitecture](../UIArchitecture/README.md); **this folder is the build brief.**

Related: [12](./12-ui-apps-packages-and-patterns.md), [13](./13-ui-contracts-auth-and-data.md), [14](./14-design-system-and-quality.md), [15](./15-deploy-infra-and-local-dev.md).

---

## 1. Role in the platform

| Layer | Of record |
|---|---|
| Backend SoR | Python + PostgreSQL ([01](./01-platform-architecture.md), [02](./02-tech-stack-python-postgres-react.md)) |
| Frontend UX | React web + Expo mobile under `ui/` |
| Authority | **API is authoritative** for authz, tenant, and data; UI hides/disables for UX only |

Product UI is **not** inside `backend/`. Browsers never call the intelligence worker.

---

## 2. Stack (frozen)

| Concern | Choice |
|---|---|
| Language | TypeScript `strict: true` |
| Web | React 19.2 + **Vite 8** (Rolldown bundler) + **React Compiler** enabled |
| Routing (web) | React Router Data Mode |
| CSS | Tailwind CSS 4 |
| Components | Source-owned `@nextgen-ui/ui-web` (shadcn-style) + Lucide; **Base UI** only under facades |
| Server state | TanStack Query |
| Forms | React Hook Form + Zod |
| Grid | `@nextgen-ui/data-grid` = TanStack Table + Virtual |
| Charts | Apache ECharts via `@nextgen-ui/charts` |
| API types | Orval (or equivalent) from **FastAPI OpenAPI** |
| Mobile | React Native + Expo **SDK 56** (New Architecture only — native libraries must support it) + **Expo Router** |
| Package manager | pnpm workspaces |
| Unit tests | Vitest + React Testing Library |
| E2E | Playwright |
| Lint/format | ESLint + Prettier (`pnpm lint` is a gate) |

### Rejected defaults

Next.js as authenticated portal host · Blazor · MUI/Ant/Chakra/HeroUI/Mantine as co-primary kits · Zustand/Redux unless TanStack Query + URL state prove insufficient · AG Grid Enterprise unless OSS grid fails acceptance.

### Component ownership (hybrid)

| Layer | Owner |
|---|---|
| Tokens, visual language, screen patterns | NextGen packages + `/patterns/*` |
| Public APIs used by features | `@nextgen-ui/ui-web`, `forms`, `data-grid`, `charts` only |
| Headless a11y primitives | `@base-ui/react` **inside** `ui-web` facades |
| Feature screens | Must **not** import Base UI / HeroUI / MUI / etc. directly |

---

## 3. Apps in the base

| App | Role |
|---|---|
| `ui/apps/main-web` | Primary business portal; reference features land here first |
| `ui/apps/admin-web` | Platform admin: users/roles/RBAC matrix, config, audit, entitlements, integrations, privacy |
| `ui/apps/mobile` | Native shell sharing contracts — not DOM components |

### Admin ownership (screens when APIs exist)

| Capability | UI owner |
|---|---|
| Users, roles, RBAC grants | `admin-web` |
| Tenant branding / settings trees | `admin-web` |
| Feature flags / entitlements / integrations | `admin-web` |
| Audit / security history / privacy holds | `admin-web` |
| Reporting catalog admin | `admin-web` |
| Support impersonation | `admin-web` — **Should** ([10 §2](./10-base-capability-matrix.md)). Read-only by default, hard session TTL, and a persistent banner naming both identities for the whole session |
| Dead-letter admin and replay | `admin-web` — **Should** |

---

## 4. Package map (create when a second consumer needs it)

```text
ui/
├── apps/admin-web|main-web|mobile
└── packages/
    ├── api-client/          # Orval mutator + fetch wrapper
    ├── api-contracts/       # generated OpenAPI types/ops
    ├── app-config/          # runtime config, env, version
    ├── auth-core/           # session adapters, MFA challenge UX helpers
    ├── cache-policy/        # keys, TTL, logout/tenant cleanup
    ├── charts/
    ├── data-grid/           # EnterpriseDataGrid
    ├── design-tokens/
    ├── forms/               # RHF+Zod field catalogue
    ├── lookups/
    ├── permissions/         # gates, hooks; codes match API functionalities
    ├── realtime/            # Signal/WS + poll fallback
    ├── route-manifest/      # compose routes/nav from features
    ├── feature-directory/   # Users/Roles-style feature packages
    ├── telemetry/           # no secrets in events
    ├── tenant-branding/
    └── ui-web/              # primitives + facades
```

**Rules:** apps → packages · packages ↛ apps · `ui-web` ↛ mobile · no circular deps · features prefer `data-grid` over raw TanStack imports.

---

## 5. AuthZ model on the client

Align with [09](./09-security-and-rbac.md):

- UI permission strings = **`auth_functionality.code`** values (e.g. `inventory.vendors`).
- **`@nextgen-ui/permissions` is generated, not hand-maintained.** Codegen reads the `x-required-permission` extension that every guarded operation emits into OpenAPI ([09 §5](./09-security-and-rbac.md)) and produces the code/level constants the gates import. A gate referencing a code the schema does not declare fails the contract gate in CI, which is how a renamed functionality is caught at build time instead of as a silently invisible button.
- Gates take required **AccessLevel** (Read/Write); Deny is server-evaluated into the snapshot.
- Route guard: unauthenticated → sign-in; missing permission → access-denied.
- `PermissionGate` hides/disables actions; **API still enforces**.
- Feature flags may hide nav; they never replace RBAC.
- Refresh permission snapshot on session events and after role changes.

Legacy `.read`/`.write` code pairs may appear during port; prefer one functionality + level long-term.

---

## 6. Minimum “UI base done” (before many AI-generated screens)

1. Shell + design tokens + showcase/`/patterns/*` consistent.  
2. Sign-in / MFA step-up / sign-out / access-denied work against Python Api/Bff.  
3. Tenant branding is presentation-only; caches tenant-scoped; cleared on switch/logout.  
4. One server-driven `EnterpriseDataGrid` list passes acceptance (page/sort/filter).  
5. One list + form + detail + dashboard reference feature end-to-end.  
6. OpenAPI codegen from FastAPI is wired in CI.  
7. `pnpm lint`, Vitest, and Playwright smoke are gates.  
8. A second feature can follow patterns/skills with little rework.

---

## 7. Browser / device support

Last two evergreen Chrome, Edge, Firefox, Safari; iOS Safari + Android Chrome for mobile web. No IE. Native: Expo-supported iOS/Android matrix.

---

## 8. Fresh-repo note

When creating a **new repository** from this blueprint, scaffold `ui/` and `backend/` together from day one. Do not wait for a .NET tree. Historical `AIDocs/UIArchitecture/*` may be copied or linked as extended design intelligence (chapters 21–31, references).

---

## Neighbor

- Apps/patterns: [12](./12-ui-apps-packages-and-patterns.md)  
- Auth/data contracts: [13](./13-ui-contracts-auth-and-data.md)  
- Design/quality: [14](./14-design-system-and-quality.md)
