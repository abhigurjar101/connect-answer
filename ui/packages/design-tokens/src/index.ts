/**
 * Connect Answer design tokens (W3C DTCG). CSS consumers import
 * `@connect/design-tokens/tokens.css` (custom properties) and, with Tailwind 4,
 * `@connect/design-tokens/tailwind.css` (the `@theme`). React Native imports `tokens`.
 */
export { tokens, type TokenName } from "./generated/tokens";

/** px values as numbers, for React Native styles. `px("space-4")` is 16. */
export function px(value: string): number {
  const parsed = Number.parseFloat(value);
  return Number.isFinite(parsed) ? parsed : 0;
}
