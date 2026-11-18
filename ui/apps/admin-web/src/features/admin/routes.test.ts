import { buildNav, buildRoutes } from "@connect/route-manifest";
import { describe, expect, it } from "vitest";

import { adminRoutes } from "./routes";

describe("admin route manifest", () => {
  it("keeps every staff screen under /admin", () => {
    const paths = buildRoutes([adminRoutes]).map((route) => (route.index ? "(index)" : route.path));
    expect(paths).toEqual([
      "(index)",
      "/admin/tenants/:tenantId",
      "/admin/notifications",
      "/admin/modules",
      "/admin/billing",
      "/admin/invitations",
      "/admin/roles",
      "/admin/audit",
    ]);
  });

  it("builds the side list in the staff portal's order", () => {
    expect(buildNav([adminRoutes]).map((area) => [area.label, area.to])).toEqual([
      ["Organizations", "/admin"],
      ["Notifications", "/admin/notifications"],
      ["Module access", "/admin/modules"],
      ["Billing", "/admin/billing"],
      ["Invitations", "/admin/invitations"],
      ["Roles and permissions", "/admin/roles"],
      ["Audit log", "/admin/audit"],
    ]);
  });

  it("loads each page lazily", async () => {
    for (const route of buildRoutes([adminRoutes])) {
      expect(typeof route.lazy).toBe("function");
    }
  });
});
