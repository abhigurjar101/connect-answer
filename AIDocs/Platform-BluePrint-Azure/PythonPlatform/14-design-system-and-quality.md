# 14 — Design system, accessibility, and UI quality gates

**Status: Decided** (2026-11-17). Parent: [11](./11-frontend-architecture.md). Extended curriculum: [UIArchitecture](../UIArchitecture/README.md) ch. 16, 21–24, 31.

---

## 1. Design tokens

Own tokens for color, typography, space, radius, elevation, motion.  
Light/dark modes required. Tenant branding overlays presentation tokens only.

No second design system in the same portal.

---

## 1a. Design language (Decided direction; values set in the design-language spec)

Goal: a modern, visually polished enterprise app. In enterprise software that comes from **craft, speed, and coherence**, not decoration.

| Area | Rule |
|---|---|
| Color space | Tokens authored in **OKLCH** (native in Tailwind 4). A neutral ramp with a slight hue toward the brand accent, never flat grey; **one** brand accent; semantic success / warning / danger / info kept separate from the accent |
| Dark theme | Designed as its own palette, not an inversion of light. Both themes pass the contrast gate in §3 |
| Tenant branding | A tenant supplies one brand color and a logo. The system **derives** the accent ramp from it and auto-checks contrast; a brand color that fails WCAG AA is adjusted in lightness, never shipped as-is ([13 §9](./13-ui-contracts-auth-and-data.md)) |
| Typography | One variable typeface family (e.g. Inter, Geist, IBM Plex) with a strict type scale; **tabular numerals** for amounts, dates, and grid columns |
| Elevation and radius | At most three surface levels; shadows used sparingly; one radius scale. Restraint is what makes it look premium |
| Translucency | Glass/blur effects only on overlays (command palette, sticky header, sheets, menus) — never on data surfaces, where they cost contrast and performance |
| Motion | Motion tokens (durations ~120 / 200 / 320 ms + standard easings). The browser **View Transitions API** for list → detail and route changes; micro-interactions on hover/press/toggle. `prefers-reduced-motion` honoured everywhere |
| Perceived speed | Optimistic updates on writes; skeletons that match the final layout; prefetch on hover / intent via router loaders + TanStack Query. Speed is the headline of the experience |
| Information design | KPI cards with sparklines; ECharts themed **entirely** from tokens; status encoded as chips and severity color so attention items read before numbers; designed empty and first-run states |
| AI interactions | Canonical patterns under `/patterns/ai-*`: natural-language grid filter (compiled to the normal server query DTO, never free SQL), document summary with citations and confidence, and accept / reject review for anything AI-drafted |
| Iconography | One icon set (Lucide), one stroke weight, one size scale |
| Token pipeline | Tokens stored in the **W3C Design Tokens (DTCG)** format in `design-tokens`, synced with the design tool (Figma/Penpot) so design and code read the same values |
| Hero screens first | Before scaling the kit, five hero screens are designed to full fidelity and approved: shell + dashboard, grid list, record workspace, complex form, command palette |

## 2. Visual principles (enterprise)

- Reproduce approved patterns; do not invent chrome per screen.  
- Dual approval: **functional** + **design** (visual checklist).  
- Prefer density-friendly enterprise layouts over marketing hero pages inside portals.  
- Inspiration (Base Web, Daisy, Chakra, MUI, Mantine, HeroUI) is **study-only** — no those packages at runtime.  
- shadcn CLI stages into `ui-web`; features never import registries or competing kits.

---

## 3. Accessibility

| Gate | Bar |
|---|---|
| Target | WCAG 2.2 AA for base shell, kit, and reference screens |
| Automation | axe (or equivalent) in Vitest/Playwright where practical |
| Keyboard | All interactive kit components operable |
| Focus | Visible; dialogs/sheets trap correctly (Base UI under facades) |
| Names | Buttons/inputs labeled; icon-only buttons have accessible names |

---

## 4. Visual acceptance checklist (screen “done”)

A screen is incomplete until a person can tick:

1. Matches a canonical pattern neighbor (`/patterns/*` or Users/Notes).  
2. Loading / empty / error / denied / success states exist.  
3. Permissions hide or disable correctly; deep link fails closed.  
4. No raw PHI/secrets in UI telemetry or console logs.  
5. Responsive: usable at desktop and mobile web breakpoints.  
6. Typography/spacing/color from tokens — no one-off hex sprawl.  
7. Primary action clear; destructive confirms.  
8. Grid/form kit used when the screen type requires them.

---

## 5. Testing and quality gates

| Gate | Tool / rule |
|---|---|
| Unit/component | Vitest + RTL |
| Lint/format | ESLint + Prettier; `pnpm lint` fails CI |
| Supply | `pnpm audit --prod` + license allowlist |
| E2E smoke | Playwright critical paths (auth, one list, one form) |
| Contract | OpenAPI client generate + typecheck against Api |
| Bundle | Entry-chunk budget (H1-class) |
| a11y smoke | axe on shell + kit samples, in **both** themes and with a sample tenant brand applied |
| Visual regression | Playwright `toHaveScreenshot` on every `/patterns/*` route and `/kit`, light and dark, desktop and mobile widths. A diff fails CI until approved |
| Frozen lockfile | `pnpm install --frozen-lockfile` in verify |

Verify entrypoint: `tools/verify-ui` (PowerShell or cross-plat equivalent) wired into release verify.

---

## 6. Performance budgets (define in `ui/` README; enforce in CI)

| Concern | Direction |
|---|---|
| Initial JS (entry) | Budget fail on regression |
| Route lazy-loading | Default for feature routes |
| Grid | Virtualize large row sets |
| Images | Prefer CDN/static; no huge uncompressed assets in kit |
| Core Web Vitals (p75, field + lab) | **INP < 200 ms**, **LCP < 2.5 s**, **CLS < 0.1**. Lab budgets checked in CI on `/patterns/*`; field values from RUM |

---

## 7. i18n readiness

**i18n scaffolding is Must** ([10 §7](./10-base-capability-matrix.md)). Retrofitting string extraction across a shipped portal costs far more than wrapping strings from the first screen, so the scaffolding ships even if only one language does.

| Item | Pri | Rule |
|---|---|---|
| Message catalogue + lookup helper in place | **Must** | Features read copy through the helper from day one |
| No hard-coded user-facing strings in feature code | **Must** | Lint rule on JSX text and common string props; violations fail `pnpm lint` |
| Catalogues shipped | **Must (one)** | The `en` catalogue may be the only one shipped. Shipping a single language satisfies the rule; hard-coding does not |
| Locale + timezone catalogues from API | Must | Localization module |
| Additional locales / message packs | Should | Add without touching feature code |
| RTL layout readiness in tokens and shell | Should | |

Dates, times, numbers, and currency go through the shared formatting helper, never through ad-hoc string building: [13 §10](./13-ui-contracts-auth-and-data.md).

---

## 8. Security/privacy on the client

- No tokens in `localStorage` for production web.  
- CSP headers on portal hosts ([15](./15-deploy-infra-and-local-dev.md)).  
- Do not render unsanitized HTML; rich text allowlist only.  
- Correlation id + app version on support diagnostics — no PII dumps.

---

## Neighbor

- Deploy: [15](./15-deploy-infra-and-local-dev.md)  
- Patterns: [12](./12-ui-apps-packages-and-patterns.md)
