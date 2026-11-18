import { defineConfig, devices, type Page, type Route } from "@playwright/test";

/**
 * One Playwright config per web app. Each starts that app's built preview (`vite preview`
 * on its fixed port), so run the app's `build` first. The repository path on the Windows
 * dev machine contains `%20`, which breaks Vite's dev server; preview works.
 *
 * E2E_PORT_<APP> overrides the port. PLAYWRIGHT_CHANNEL=chrome (or msedge) uses an installed browser instead of the bundled
 * Chromium, for machines where `playwright install` is not wanted.
 */
export function appConfig(app: "marketing-web" | "main-web" | "admin-web", defaultPort: number) {
  const channel = process.env.PLAYWRIGHT_CHANNEL || undefined;
  // E2E_PORT_MARKETING_WEB (etc.) moves one preview off its usual port when that port is busy.
  const port = Number(process.env[`E2E_PORT_${app.replace("-", "_").toUpperCase()}`]) || defaultPort;
  return defineConfig({
    testDir: ".",
    outputDir: `../../test-results/${app}`,
    reporter: process.env.CI ? [["list"], ["junit", { outputFile: `../../test-results/${app}.xml` }]] : "list",
    retries: process.env.CI ? 1 : 0,
    use: {
      ...devices["Desktop Chrome"],
      channel,
      baseURL: `http://localhost:${port}`,
      trace: "retain-on-failure",
    },
    webServer: {
      command: `${process.env.PNPM_COMMAND ?? "pnpm"} --filter @connect/${app} exec vite preview --port ${port} --strictPort`,
      url: `http://localhost:${port}`,
      reuseExistingServer: !process.env.CI,
      timeout: 60_000,
    },
  });
}

/** API calls straight to the API (cookie mode, admin-web) or through the BFF (main-web). */
const API_OR_BFF = /\/api\/v1\/|\/bff\//;

/**
 * Answers API and BFF calls in the browser so the smoke tests need no backend. Keys are
 * API paths without `/api/v1` (`/auth/me`), reached directly or as `/bff/api/...`, and
 * BFF endpoints as `/bff/session`. Unlisted paths get a 404 in the API's error shape.
 * CORS headers let the cross-origin calls through.
 */
export async function stubApi(page: Page, answers: Record<string, unknown>): Promise<void> {
  await page.route(API_OR_BFF, async (route: Route) => {
    const request = route.request();
    const origin = (await request.headerValue("origin")) ?? "*";
    const cors = {
      "access-control-allow-origin": origin,
      "access-control-allow-credentials": "true",
      "access-control-allow-headers": "*, content-type, x-client-version, x-client-platform",
      "access-control-allow-methods": "GET, POST, PUT, DELETE, OPTIONS",
    };
    if (request.method() === "OPTIONS") {
      await route.fulfill({ status: 204, headers: cors });
      return;
    }
    const path = new URL(request.url()).pathname.replace(/^\/api\/v1/, "").replace(/^\/bff\/api/, "");
    if (path in answers) {
      const answer = answers[path];
      const status = typeof answer === "number" ? answer : 200;
      await route.fulfill({
        status,
        headers: cors,
        contentType: "application/json",
        body: typeof answer === "number" ? JSON.stringify({ error: { code: "x", message: "x" } }) : JSON.stringify(answer),
      });
      return;
    }
    await route.fulfill({
      status: 404,
      headers: cors,
      contentType: "application/json",
      body: JSON.stringify({ error: { code: "not_found", message: "not found" } }),
    });
  });
}
