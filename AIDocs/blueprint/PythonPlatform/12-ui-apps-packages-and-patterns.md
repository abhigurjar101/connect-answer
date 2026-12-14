# 12 — UI apps, packages, and screen patterns

**Status: Decided** (2026-11-17). Parent: [11-frontend-architecture.md](./11-frontend-architecture.md).

---

## 1. Feature registration (every web feature)

Each feature declares (code or imported manifest):

| Concern | Contract |
|---|---|
| Routes | Path, lazy page, `RequireAuth` / `RequirePermission(code, level)` |
| Navigation | Label, icon, permission, order, portal (`main` \| `admin`) |
| Permissions | Same functionality codes as backend modules |
| API ops | OpenAPI operation ids only |
| Tests | Unit/component + E2E tags for critical paths |
| Telemetry | Feature name; no sensitive payloads |

Apps compose features; features do not import other apps.

Portals build the router from `@nextgen-ui/route-manifest`. Post-login return path keeps path/query/hash and rejects open redirects.

---

## 2. Canonical screen patterns

Static templates: `main-web` `/patterns/*`. Live golden neighbors: Users/Roles + Notes (or Sample).

| Type | Must include | Must not |
|---|---|---|
| **Listing** | `ListPage` + `PageHeader` + primary action + `EnterpriseDataGrid` (`fill`, filter, paging, row actions, loading/empty/error) | Embed create form on list route; ad-hoc filters when grid toolbar already provides them |
| **Form create/edit** | `FormCard` + `FormSection`s + kit fields + validation summary + Save/Cancel + unsaved warning; pinned actions on record edit | Ungrouped field dump; custom inputs when kit field exists |
| **Detail** | Identity, status, actions, `FieldList`/sections, skeletons, not-found | Invent a third chrome beyond read-only vs edit-in-place |
| **Dashboard** | Heading, refresh, KPI cards, chart panels, loading/empty/error; **server aggregates only** | Client-invented fake series/trends |
| **Settings** | Grouped sections + short copy + confirm destructive | Flat unrelated toggles |
| **Admin configuration** | Left group rail + search + right editors (large catalogs) | One infinite form |
| **Entity workspace** | Identity banner + peer tabs + attention rail when needed | Third unapproved chrome |

Complex forms: tabs + wide `FormSection` + `FieldGrid` + sticky `FormActions`.  
Wizards: kit `Wizard` only for multi-step creates.

**Design approval:** no screen is “done” without the visual acceptance checklist ([14](./14-design-system-and-quality.md)).

---

## 3. EnterpriseDataGrid expectations

| Maturity | Behaviors |
|---|---|
| G1 | Server page/sort/filter; export-all job UX; column resize/order basics |
| G2 | Floating filters; side panel; selection; saved **personal** views |
| G3 | Server groups; bulk jobs; partial success; group drop zone |
| G4 | List chrome parity (settings gear, consistent toolbar) on Users/Roles-class lists |

Features import `@nextgen-ui/data-grid` only. Server owns query semantics; client maps URL/grid state ↔ API query DTO.

Personal saved views → `user_grid_view` (soft-deletable). Shared views later.

---

## 4. Forms kit

- RHF + Zod schemas shared where mobile needs the same rules.  
- Map API field errors into form state.  
- Unsaved navigation warning.  
- Common fields live in `@nextgen-ui/forms`; do not fork inputs per feature.  
- Rich text (when needed): fixed allowlisted tag set only.

---

## 5. Shell and navigation

- App shell: sidebar and/or top bar, content width, breadcrumbs, account menu, and a **command palette (⌘K / Ctrl+K)** — **Must**, with navigation *and* actions (create, open record by id, switch theme, jump to settings), filtered by the permission snapshot ([14 §1a](./14-design-system-and-quality.md)).  
- Keyboard-first: documented shortcuts for grid navigation, row actions, and form save/cancel; a `?` overlay lists them.  
- Nav filtered by permission snapshot.  
- Density + theme controls as presentation prefs.  
- Access-denied and route-error pages required.  
- Lazy routes; entry-chunk budget enforced in verify.

---

## 6. Reference / training surfaces (ship in base)

| Route / area | Purpose |
|---|---|
| `/kit` or showcase | Component gallery |
| `/patterns/list\|form\|detail\|dashboard\|settings` | Canonical layouts |
| `/patterns/enterprise-config` | Admin configuration training |
| `/patterns/enterprise-workspace` | Entity workspace training |
| `/patterns/enterprise-form` | Complex form training |
| Users / Roles / Sample Notes | Live golden product neighbors |

---

## 7. Mobile screen rules

- Expo Router file routes.  
- Share: contracts, Zod, permission codes, API client shapes, cache-policy rules.  
- Do **not** share: DOM, Tailwind class strings, `ui-web`, web grid.  
- SecureStore for small credentials only.  
- Push = signal → re-fetch authorized data.  
- Default: online required for mutations; offline only with explicit conflict rules.  
- Deep link → re-fetch; never trust push payload as SoR.

---

## 8. Portal screen inventory (base product UI)

Ship when matching APIs land (see [10](./10-base-capability-matrix.md)):

### main-web
Sign-in / MFA · shell · dashboard · profile · notifications bell · Sample/Notes · documents · reporting viewer · approvals inbox · search · AI-lab (metadata) as designed · account lifecycle landing pages

### admin-web
Users · Roles · RBAC matrix (features/functionalities/grants) · configuration tree · entitlements · integrations · audit · privacy holds · webhooks · reporting admin · tenant branding · **dead-letter admin and replay** (Should) · **support impersonation** (Should)

The dead-letter screen is a list of failed messages, jobs, and workflow instances with their source, attempt count, and error summary, plus a single audited **replay** action and a bulk replay for a filtered set. Replaying is a write and needs its own functionality code — a read-only operator must not be able to re-fire a side effect.

### mobile
Login · home KPI · profile · notification entry · one reference list/detail vertical slice

---

## Neighbor

- Contracts: [13](./13-ui-contracts-auth-and-data.md)  
- Design/quality: [14](./14-design-system-and-quality.md)
