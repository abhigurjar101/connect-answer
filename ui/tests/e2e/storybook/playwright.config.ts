import { defineConfig, devices } from "@playwright/test";

/**
 * axe on every Storybook story in light and dark. Serves the static build, so run
 * `pnpm --filter @connect/ui-web run build-storybook` first. E2E_PORT_STORYBOOK moves the port.
 */
const port = Number(process.env.E2E_PORT_STORYBOOK) || 6007;

export default defineConfig({
  testDir: ".",
  outputDir: "../../test-results/storybook",
  reporter: process.env.CI ? [["list"], ["junit", { outputFile: "../../test-results/storybook.xml" }]] : "list",
  use: {
    ...devices["Desktop Chrome"],
    channel: process.env.PLAYWRIGHT_CHANNEL || undefined,
    baseURL: `http://localhost:${port}`,
    trace: "retain-on-failure",
  },
  webServer: {
    command: `${process.env.PNPM_COMMAND ?? "pnpm"} --filter @connect/ui-web exec vite preview --outDir storybook-static --port ${port} --strictPort`,
    url: `http://localhost:${port}`,
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
  },
});
