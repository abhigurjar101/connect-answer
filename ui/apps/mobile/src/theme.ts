import { px, tokens } from "@connect/design-tokens";

/** Design tokens as React Native values. No CSS or Tailwind on mobile. */
export const theme = {
  color: {
    canvas: tokens["az-canvas"],
    surface: tokens["az-surface"],
    text: tokens["az-text"],
    subtle: tokens["az-subtle"],
    rule: tokens["az-rule"],
    accent: tokens["color-accent"],
    accentInk: tokens["color-accent-ink"],
    danger: tokens["az-danger"],
  },
  space: {
    2: px(tokens["space-2"]),
    3: px(tokens["space-3"]),
    4: px(tokens["space-4"]),
    5: px(tokens["space-5"]),
  },
  radius: px(tokens["az-radius"]),
  control: 44,
} as const;
