# UI and UX

- Apps: `ui/apps/marketing-web`, `main-web` (`/app`), `admin-web` (`/admin`), `mobile`. Shared code in `ui/packages/*`.
- Components: `ui/packages/ui-web` (source-owned, with the shared Azure DevOps `AppShell`).
- Design tokens: W3C DTCG in `ui/packages/design-tokens/tokens/` (`brand.tokens.json` plus `shell.tokens.json`), built into CSS custom properties, a Tailwind 4 `@theme` and React Native values with `pnpm --filter @connect/design-tokens build`.
- Accessibility: every screen has a skip link, visible focus and labelled fields. Check new screens the same way.
- Mockups: keep them free of real patient or customer content.
- Screen map for the December demo: `../14-Demo-Delivery/designs/`.
