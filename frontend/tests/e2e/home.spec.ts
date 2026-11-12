import { expect, test } from "@playwright/test";

test("home page links to the client and staff areas", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /AI employees/i })).toBeVisible();
  await page.getByRole("link", { name: "Staff admin" }).click();
  await expect(page.getByRole("heading", { name: "Tenants" })).toBeVisible();
});
