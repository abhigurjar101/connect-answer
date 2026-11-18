import { expect, test } from "@playwright/test";

test("home page renders and sends sign-in and staff links to their own apps", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: /From fax to booked setup/ })).toBeVisible();
  await expect(page.getByRole("link", { name: "Client workspace" })).toHaveAttribute(
    "href",
    "http://localhost:4174/app",
  );
  await expect(page.getByRole("link", { name: "Staff admin" })).toHaveAttribute(
    "href",
    "http://localhost:4175/admin",
  );
});

test("inner public pages load lazily", async ({ page }) => {
  for (const path of ["/platform", "/ai-employees", "/customers", "/company"]) {
    await page.goto(path);
    await expect(page.locator("h1").first()).toBeVisible();
  }
});

test("the website chat keeps nothing in browser storage", async ({ page }) => {
  await page.goto("/");
  const stored = await page.evaluate(() => ({
    session: window.sessionStorage.length,
    local: window.localStorage.length,
  }));
  expect(stored).toEqual({ session: 0, local: 0 });
});
