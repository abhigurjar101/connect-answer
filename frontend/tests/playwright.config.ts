import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  use: {
    baseURL: "http://127.0.0.1:4173",
    ...devices["Desktop Chrome"],
  },
  webServer: {
    command: "pnpm --filter @connect/web preview --host 127.0.0.1 --port 4173",
    port: 4173,
    reuseExistingServer: true,
  },
});
