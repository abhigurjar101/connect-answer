import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";

/**
 * The lint base for every ui/ workspace. `pnpm lint` is a gate (blueprint 14 §5).
 *
 * The import rules carry the blueprint's boundaries: an app never imports another app,
 * and feature code never imports Base UI directly (only `@connect/ui-web` facades may).
 */
export default tseslint.config(
  {
    ignores: [
      "dist",
      "storybook-static",
      "coverage",
      "src/generated",
      "playwright-report",
      "test-results",
      ".expo",
    ],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ["**/*.{ts,tsx}"],
    plugins: { "react-hooks": reactHooks },
    rules: {
      "react-hooks/rules-of-hooks": "error",
      "react-hooks/exhaustive-deps": "warn",
      "@typescript-eslint/no-unused-vars": [
        "error",
        { argsIgnorePattern: "^_", varsIgnorePattern: "^_" },
      ],
      "no-restricted-imports": [
        "error",
        {
          patterns: [
            {
              group: ["**/apps/*", "@connect/marketing-web", "@connect/main-web", "@connect/admin-web", "@connect/mobile"],
              message: "An app never imports another app. Move shared code to ui/packages.",
            },
            {
              group: ["@base-ui/react", "@base-ui/react/*"],
              message: "Use the @connect/ui-web facade. Base UI is only imported inside ui-web.",
            },
            {
              group: ["@tanstack/react-table", "@tanstack/react-virtual"],
              message: "Use @connect/data-grid. TanStack Table is only imported inside data-grid.",
            },
          ],
        },
      ],
    },
  },
);
