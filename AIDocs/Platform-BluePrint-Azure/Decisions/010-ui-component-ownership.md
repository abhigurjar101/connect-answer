# 010 — UI component ownership and foundations

**Status: Decided** (2026-11-07).

Supersedes the “no headless library” clause of [007](./007-source-owned-widgets.md). Does not reopen [002](./002-frontend-location-and-stack.md) stack location or Tailwind/shadcn design approach. Does not reopen [005](./005-ui-enterprise-grid-vendor.md).

## Decision

**Ownership model: Hybrid.**

| Layer | Owner |
|---|---|
| Design tokens, visual language, screen patterns | NextGen (`design-tokens`, `@nextgen-ui/ui-web`, `/patterns/*`) |
| Public component APIs used by features | NextGen facades only (`@nextgen-ui/ui-web`, `forms`, `data-grid`, `charts`) |
| Accessible interaction / focus / keyboard primitives | Maintained open source — **Base UI** (`@base-ui/react`) under facades |
| Tables, forms engine, charts, server state | TanStack Table/Virtual, RHF+Zod, ECharts, TanStack Query (unchanged) |

Business screens **must not** import `@base-ui/react`, HeroUI, MUI, Chakra, Ant Design, DaisyUI, or Mantine directly.

## Adopted

- **Primary foundation:** source-owned NextGen design system + Tailwind CSS 4 + Lucide.
- **Headless primitives:** `@base-ui/react` inside `@nextgen-ui/ui-web` (Phases 1–4 — see [30](../UIArchitecture/30-ui-web-base-ui-registry.md)).
- **Specialized libs:** keep TanStack, RHF, Zod, ECharts.

## Evaluated, not adopted as primary

| Library | Role |
|---|---|
| HeroUI v3 | **Bake-off complete** ([29](../UIArchitecture/29-heroui-bakeoff.md)) — hybrid wins on 4/5 screens; inspiration only; **not** adopted; no `@heroui/*` |
| **Mantine** ([28](../UIArchitecture/28-mantine-inspiration-gaps.md)) | Strong prebuilt surface (120+ components, Combobox, dates, spotlight, dropzone). Studied 2026-11-07. **Inspiration only** — not headless; would replace NextGen tokens via `MantineProvider` |
| Ant Design, MUI, Chakra, DaisyUI, Uber Base Web | Inspiration only ([26](../UIArchitecture/26-baseweb-inspiration-gaps.md), [27](../UIArchitecture/27-daisy-chakra-mui-inspiration.md)); **prohibited** as co-primary component libraries |

## Rejected patterns

- Two general-purpose UI kits in the same portal (e.g. shadcn-styled NextGen + HeroUI buttons).
- Features styling Base UI / Radix nodes without going through NextGen exports.
- Blind major upgrades of UI foundations without tests + visual checklist.

## Migration rule

Public `ui-web` APIs stay stable. Base UI is an implementation detail. Facades listed in [30](../UIArchitecture/30-ui-web-base-ui-registry.md).

## Upgrade policy

| Type | Approach |
|---|---|
| `@base-ui/react` and other npm deps | Pinned versions; automated PRs; ui-web tests |
| Source-owned / shadcn-copied files | Selective upstream merge |
| NextGen patterns | Design gate ([24](../UIArchitecture/24-visual-acceptance-checklist.md)) |

## References

- [UiDesignIntelligence](../Features/UiDesignIntelligence/design.md)
- [26](../UIArchitecture/26-baseweb-inspiration-gaps.md)–[30](../UIArchitecture/30-ui-web-base-ui-registry.md)
- Base UI: https://base-ui.com/
- Mantine: https://mantine.dev/
- HeroUI: https://heroui.com/
