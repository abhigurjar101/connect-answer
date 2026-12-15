import { Bot, House, Settings } from "lucide-react";
import { describe, expect, it } from "vitest";

import { accessFrom } from "../classic/shell/access";
import type { NavNode } from "../classic/registry/registry";
import { accessWithModules } from "./access";
import { allowedBuckets } from "./HomeCards";
import { menuAreas } from "./menu";

const tree: NavNode[] = [
  {
    id: "dashboards",
    title: "Dashboard",
    order: 1,
    group: true,
    children: [
      { id: "user", title: "User", order: 1, to: "/classic/dashboard/user", children: [] },
      { id: "report", title: "Closed", order: 2, to: "/classic/dashboard/report", children: [] },
    ],
  },
  { id: "billing", title: "Billing", order: 5, to: "/classic/billing/billingDashboard", children: [] },
  { id: "admin", title: "Admin", order: 16, to: "/classic/admin/adminDashboard", icon: Settings, children: [] },
];
const classicPages = [
  { path: "/classic/dashboard/user", title: "User", newPath: "/app" },
  { path: "/classic/billing/billingDashboard", title: "Billing", newPath: "/app/claims" },
  { path: "/classic/admin/adminDashboard", title: "Admin", newPath: "/app/setup" },
];
const appAreas = [
  { key: "home", label: "Overview", to: "/app", icon: House },
  { key: "employees", label: "AI employees", to: "/app/employees", icon: Bot },
  { key: "setup", label: "Setup", to: "/app/setup", icon: Settings, pages: [{ to: "/app/setup", label: "Setup" }, { to: "/app/users", label: "Users" }] },
];
const built = new Set(["/app", "/app/setup", "/app/users", "/app/employees"]);

describe("menuAreas", () => {
  const areas = menuAreas(tree, appAreas, classicPages, built, () => true);

  it("keeps the classic order and groups, then the /app-only areas", () => {
    expect(areas.map((area) => area.label)).toEqual(["Dashboard", "Billing", "Admin", "AI employees"]);
    expect(areas[0]!.pages).toEqual([
      { to: "/app", label: "User" },
      { to: "/classic/dashboard/report", label: "Closed" },
    ]);
  });

  it("links to /app where that page is built, and to classic until then", () => {
    expect(areas.find((area) => area.key === "billing")!.to).toBe("/classic/billing/billingDashboard");
    expect(areas.find((area) => area.key === "admin")!.to).toBe("/app/setup");
  });

  it("puts a matching /app area's pages under the classic entry", () => {
    expect(areas.find((area) => area.key === "admin")!.pages).toEqual(appAreas[2]!.pages);
    expect(areas.some((area) => area.key === "setup" || area.key === "home")).toBe(false);
  });

  it("hides an entry whose module the organization lacks", () => {
    const none = menuAreas(tree, appAreas, classicPages, built, (key) => key !== "employees");
    expect(none.map((area) => area.key)).not.toContain("employees");
  });
});

describe("access", () => {
  it("shows everything when the permissions or modules cannot be read", () => {
    const open = accessWithModules(accessFrom(null, false), null);
    expect(open.can("orders.see")).toBe(true);
    expect(open.hasModule("workqueue")).toBe(true);
  });

  it("hides what is denied or not enabled once they are known", () => {
    const known = accessWithModules(accessFrom({ "orders.see": "deny" }, false), ["employees"]);
    expect(known.can("orders.see")).toBe(false);
    expect(known.hasModule("workqueue")).toBe(false);
    expect(known.hasModule("employees")).toBe(true);
  });
});

describe("home cards", () => {
  it("show order cards only with orders.see, and work-queue cards only with the module", () => {
    const ids = (sheet: Record<string, "deny" | "read" | "write">, modules: string[]) =>
      allowedBuckets(accessWithModules(accessFrom(sheet, false), modules)).map((bucket) => bucket.id);
    expect(ids({ "orders.see": "read", "workqueue.see": "read" }, ["workqueue"])).toHaveLength(6);
    expect(ids({ "orders.see": "deny", "workqueue.see": "read" }, ["workqueue"])).toEqual(["needs-you", "overdue"]);
    expect(ids({ "orders.see": "read", "workqueue.see": "read" }, [])).toEqual(["open", "unassigned", "approval", "hold"]);
  });

  it("show nothing gated while access is still being read", () => {
    const loading = accessWithModules(accessFrom(null, false), null, true);
    expect(allowedBuckets(loading)).toEqual([]);
  });
});
