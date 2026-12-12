# 007 — Source-owned widgets stay in ui-web

**Status: Decided** (2026-11-05).

Closes audit finding B3 ([20](../UIArchitecture/20-external-reference-audit.md)).

## Decision

Interactive widgets stay source-owned in `@nextgen-ui/ui-web`. Radix is not a dependency. The listed APG gaps are closed in the widgets themselves: menu focus and `aria-activedescendant`, Tab closes the menu, Tabs Home/End, one Escape handler for the top layer, reposition on scroll, and a body scroll lock.

Public `ui-web` APIs stay the same.

**Update (2026-11-07):** [010](./010-ui-component-ownership.md) adopts **Base UI** (`@base-ui/react`) as the headless foundation **under** NextGen facades. Radix remains unused. Widgets stay source-owned at the public API; Base UI is an implementation detail for focus, keyboard, and overlay behavior. Feature apps still must not import Base UI directly.
