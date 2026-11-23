import { expect, test } from "@playwright/test";

import { stubApi } from "../shared";

// On localhost without Entra settings the staff portal uses the local sign-in, which
// sends development headers; the stubbed API answers them.
const me = { email: "staff@example.test", roles: ["Staff", "Staff.SuperAdmin"], permissions: ["audit.read"] };

test("the staff portal opens in the shared shell with every area", async ({ page }) => {
  await stubApi(page, {
    "/admin/me": me,
    "/admin/alerts": { items: [], total: 2 },
    "/admin/tenants": { items: [], total: 0, counts: {} },
  });
  await page.goto("/admin");
  const nav = page.getByRole("navigation", { name: "Staff" });
  for (const label of [
    "Organizations",
    "Notifications",
    "Module access",
    "Billing",
    "Invitations",
    "Roles and permissions",
    "Audit log",
  ]) {
    await expect(nav.getByRole("link", { name: new RegExp(`^${label}`) })).toBeVisible();
  }
  await expect(page.getByLabel("Local staff sign-in")).toBeVisible();
});

test("the audit log pages through EnterpriseDataGrid", async ({ page }) => {
  await stubApi(page, {
    "/admin/me": me,
    "/admin/alerts": { items: [], total: 0 },
    "/admin/audit": {
      items: [
        {
          id: "a1",
          occurred_at: "2026-11-18T10:00:00Z",
          actor_email: "staff@example.test",
          action: "tenant.approved",
          tenant_id: null,
          subject: "Acme DME",
          reason: "Checked the paperwork",
        },
      ],
      total: 1,
    },
  });
  await page.goto("/admin/audit");
  await expect(page.getByRole("heading", { name: "Audit log" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "tenant.approved" })).toBeVisible();
  await expect(page.getByText("Showing 1 to 1 of 1")).toBeVisible();
});
