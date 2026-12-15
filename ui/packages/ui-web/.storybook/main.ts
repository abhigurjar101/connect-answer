import type { StorybookConfig } from "@storybook/react-vite";

/**
 * Storybook for the shared kit (M1): every component in light and dark (toolbar), with the
 * accessibility panel. `ui/tests/e2e/storybook` runs axe on every story in both themes.
 */
const config: StorybookConfig = {
  framework: "@storybook/react-vite",
  // Classic's stories sit beside the kit so each look decision is seen in both (UI polish).
  stories: [
    "../src/**/*.stories.tsx",
    "../../data-grid/src/**/*.stories.tsx",
    "../../../apps/main-web/src/classic/**/*.stories.tsx",
  ],
  addons: ["@storybook/addon-a11y", "@storybook/addon-themes"],
  core: { disableTelemetry: true },
};

export default config;
