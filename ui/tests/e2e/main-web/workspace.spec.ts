import { expect, test } from "@playwright/test";

import { stubApi } from "../shared";

// main-web runs in BFF mode by default: the session is `/bff/session` and the API is
// reached as `/bff/api/...` on the same origin (VITE_BFF_URL empty).

const bffSession = {
  authenticated: true,
  user_id: "u1",
  tenant_key: "acme",
  expires_at: "2026-11-18T12:00:00Z",
};

const me = {
  user: { id: "u1", email: "owner@example.test", full_name: "Owner" },
  tenants: [
    { id: "t1", name: "Acme DME", slug: "acme", role: "owner", code: "ACME", lifecycle_status: "active" },
  ],
};

test("an unknown visitor is sent through the BFF sign-in with return_to", async ({ page }) => {
  await stubApi(page, { "/bff/session": 401 });
  await page.goto("/app/users");
  await expect(page).toHaveURL(/\/bff\/login\?return_to=%2Fapp%2Fusers$/);
});

test("the login page answers Hydra's challenge with the selected organization", async ({ page }) => {
  const posted: unknown[] = [];
  await stubApi(page, { "/bff/session": 401 });
  await page.route("**/bff/hydra/login", async (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    posted.push(body);
    if (!body.organization) {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          choose_organization: true,
          organizations: [
            { code: "CA-ACME0001", name: "Acme DME" },
            { code: "CA-BIRCH001", name: "Birch Sleep" },
          ],
        }),
      });
      return;
    }
    await route.fulfill({
      status: 401,
      contentType: "application/json",
      body: JSON.stringify({ error: { code: "invalid_credentials", message: "no" } }),
    });
  });

  await page.goto(`/login?login_challenge=${"c".repeat(2000)}`);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByText("Enter your business email.")).toBeVisible();

  await page.getByLabel("Business email").fill("owner@example.test");
  await page.getByLabel("Password", { exact: true }).fill("not the password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByLabel("Organization", { exact: true }).selectOption({ label: "Birch Sleep" });
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByText("That email and password don't match. Try again.")).toBeVisible();
  expect(posted).toHaveLength(2);
  expect(posted[0]).toMatchObject({ organization: "", email: "owner@example.test" });
  expect(posted[1]).toMatchObject({ organization: "CA-BIRCH001", email: "owner@example.test" });
});

test("a failed sign-in shows a generic message instead of looping", async ({ page }) => {
  await stubApi(page, { "/bff/session": 401 });
  await page.goto("/login?error=signin_failed");
  await expect(page.getByText("Sign-in did not complete. Try again.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
});

test("the workspace keeps the classic menu placement, with Ctrl+K and the theme", async ({ page }) => {
  // The permission sheet and the module list answer 404 here: the menu shows everything.
  await stubApi(page, { "/bff/session": bffSession, "/auth/me": me });
  await page.goto("/app/setup");
  const nav = page.getByRole("navigation", { name: "Main menu" });
  await expect(nav.getByRole("link", { name: "Mail" })).toBeVisible();
  const labels = await nav.locator(".az-hubs > li > a").allInnerTexts();
  expect(labels.slice(0, 4).map((text) => text.trim())).toEqual(["Dashboard", "Compliance", "Patient Dashboard", "Mail"]);
  // Built /app pages link there; the rest open the classic screen.
  await expect(nav.getByRole("link", { name: "Admin" })).toHaveAttribute("href", "/app/setup");
  await expect(nav.getByRole("link", { name: "Mail" })).toHaveAttribute("href", "/classic/email");
  await expect(nav.getByRole("link", { name: "Checklist" })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Breadcrumb" }).getByRole("link", { name: "Acme DME" })).toBeVisible();

  await page.keyboard.press("Control+k");
  await page.getByRole("combobox").fill("users");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/app\/users$/);

  await page.getByRole("button", { name: /^Theme: Follow the system/ }).click();
  await page.getByRole("button", { name: /^Theme: Light/ }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
});

test("the account pages are all reachable", async ({ page }) => {
  await stubApi(page, {
    "/bff/session": 401,
    "/auth/terms": { version: "2026-01" },
    "/tenants/organization-types": [],
  });
  for (const path of ["/register", "/forgot-password", "/verify-email", "/reset-password", "/accept-invite"]) {
    await page.goto(path);
    await expect(page.locator("h1").first()).toBeVisible();
  }
});

test("a normal build ships no mock service worker and registers none", async ({ page }) => {
  await stubApi(page, { "/bff/session": bffSession, "/auth/me": me });
  await page.goto("/app");
  await expect(page.getByText("Acme DME").first()).toBeVisible();
  const registrations = await page.evaluate(async () => (await navigator.serviceWorker.getRegistrations()).length);
  expect(registrations).toBe(0);
  await expect(page.getByText("Mock data")).toHaveCount(0);
  // The preview server answers unknown paths with index.html, so a missing worker is HTML.
  const worker = await page.request.get("/mockServiceWorker.js");
  expect(worker.headers()["content-type"]).toContain("text/html");
});
