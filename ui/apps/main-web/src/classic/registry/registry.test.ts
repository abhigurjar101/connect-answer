import { describe, expect, it } from "vitest";

import { classicModules, classicRouteMap } from "./index";
import { activeItem, navTree, problems, routeMap } from "./registry";
import type { ClassicModule } from "./types";

const everyone = { can: () => true, canManage: true };
const Page = () => null;

describe("the classic module registry", () => {
  it("finds every module folder and they agree with each other", () => {
    expect(classicModules.map((module) => module.id).sort()).toEqual([
      "admin",
      "ai-employees",
      "billing",
      "chat-portals",
      "compliance-resupply-calendar",
      "crm-reports",
      "home",
      "inventory",
      "patients-orders",
      "payables",
    ]);
    expect(problems(classicModules)).toEqual([]);
  });

  it("builds the old left menu in its order, with the AI employees before Product Tour", () => {
    const tree = navTree(classicModules, everyone);
    expect(tree.map((node) => node.title)).toEqual([
      "Dashboard",
      "Compliance",
      "Patient Dashboard",
      "Mail",
      "Billing",
      "AP Dashboard",
      "Inventory",
      "Report",
      "Calendar",
      "Document Management",
      "Resupply",
      "CRM",
      "Care Navigator",
      "Facility Portal",
      "Admin",
      "AI Employees",
      "Product Tour",
    ]);
    expect(tree[0]!.children.map((node) => node.title)).toEqual(["User", "Closed"]);
    expect(tree.find((node) => node.id === "reports")!.children.map((node) => node.title)).toEqual([
      "Business Intelligence",
      "CA Report",
      "Power BI Report",
    ]);
  });

  it("hides what the person may not see, and a group left empty", () => {
    const tree = navTree(classicModules, { can: (code) => code !== "reporting.see" && code !== "billing.see", canManage: false });
    const titles = tree.map((node) => node.title);
    expect(titles).not.toContain("Report");
    expect(titles).not.toContain("Billing");
    expect(titles).not.toContain("Admin");
    expect(titles).not.toContain("Patient Registration");
    expect(titles).toContain("Inventory");
  });

  it("every registered menu item opens a registered page", () => {
    const paths = new Set(classicModules.flatMap((module) => module.pages.map((page) => page.path)));
    for (const item of classicModules.flatMap((module) => module.nav)) {
      if (item.to) expect(paths, item.id).toContain(item.to);
    }
  });

  it("maps pages between the looks, keeping the record", () => {
    expect(classicRouteMap.toClassic("/app")).toBe("/classic/dashboard/user");
    expect(classicRouteMap.toNew("/classic/dashboard/user")).toBe("/app");
    expect(classicRouteMap.toClassic("/app/orders/o-1")).toBe("/classic/dashboard/user/orders/o-1");
    expect(classicRouteMap.toNew("/classic/intake/cases/c-9")).toBe("/app/intake/cases/c-9");
    expect(classicRouteMap.toClassic("/app/claims")).toBe("/classic/billing/billingDashboard");
    expect(classicRouteMap.toClassic("/app/sam/")).toBe("/classic/sam");
    // No equivalent: the switch opens the other look's home page instead.
    expect(classicRouteMap.toClassic("/app/workflows")).toBeNull();
    expect(classicRouteMap.toNew("/classic/product-tour")).toBeNull();
  });

  it("prefers the more specific of two matching pages", () => {
    const modules: ClassicModule[] = [
      {
        id: "a",
        builder: "test",
        nav: [],
        pages: [
          { path: "/classic/x/:id", title: "X", component: Page, newPath: "/app/x/:id" },
          { path: "/classic/x/new", title: "New X", component: Page, newPath: "/app/x/new" },
        ],
      },
    ];
    expect(routeMap(modules).toClassic("/app/x/new")).toBe("/classic/x/new");
    expect(routeMap(modules).toClassic("/app/x/7")).toBe("/classic/x/7");
  });

  it("names what is wrong with a module set", () => {
    const modules: ClassicModule[] = [
      {
        id: "a",
        builder: "test",
        nav: [
          { id: "one", title: "One", order: 1, to: "/classic/one" },
          { id: "lost", title: "Lost", order: 2, to: "/elsewhere", parent: "nogroup" },
          { id: "empty", title: "Empty", order: 3 },
        ],
        pages: [
          { path: "/classic/one", title: "One", component: Page },
          { path: "/classic/blank", title: "Blank" },
        ],
      },
      {
        id: "a",
        builder: "test",
        nav: [{ id: "one", title: "Again", order: 1, to: "/classic/one" }],
        pages: [{ path: "/classic/one", title: "Again", component: Page }],
      },
    ];
    const found = problems(modules);
    expect(found).toContain("module a is declared twice");
    expect(found).toContain("menu item one is declared by a and a");
    expect(found).toContain("page /classic/one is declared by a and a");
    expect(found).toContain("menu item lost goes outside /classic: /elsewhere");
    expect(found).toContain("menu item lost sits in nogroup, which is not a group");
    expect(found).toContain("menu item empty has no path");
    expect(found).toContain("page /classic/blank has nothing to show");
  });

  it("marks the menu item that owns a deeper page", () => {
    const tree = navTree(classicModules, everyone);
    expect(activeItem(tree, "/classic/billing/billingDashboard/deposit")?.id).toBe("billing");
    expect(activeItem(tree, "/classic/dashboard/user/orders/1")?.id).toBe("user");
    expect(activeItem(tree, "/classic/employees/usage")?.id).toBe("aiUsage");
  });
});
