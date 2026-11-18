import { describe, expect, it } from "vitest";

import { buildNav, buildRoutes, safeReturnPath, type FeatureManifest } from "./index";

const lazyPage = async () => ({ Component: () => null });

const manifests: FeatureManifest[] = [
  {
    feature: "setup",
    routes: [
      {
        path: "/app/setup",
        lazy: lazyPage,
        handle: { crumb: "Setup" },
        nav: { key: "setup", label: "Setup", order: 2 },
      },
    ],
  },
  {
    feature: "home",
    routes: [
      {
        path: "/app",
        lazy: lazyPage,
        nav: { key: "home", label: "Overview", order: 1 },
        children: [{ index: true, lazy: lazyPage }],
      },
      {
        path: "/app/billing",
        lazy: lazyPage,
        nav: { key: "billing", label: "Billing", order: 3, permission: "billing.manage" },
      },
    ],
  },
];

describe("buildRoutes", () => {
  it("keeps paths, marks the feature on each handle, and keeps index children", () => {
    const routes = buildRoutes(manifests);
    expect(routes.map((route) => route.path)).toEqual(["/app/setup", "/app", "/app/billing"]);
    expect(routes[0]?.handle).toEqual({ feature: "setup", crumb: "Setup" });
    expect(routes[1]?.children?.[0]).toMatchObject({ index: true });
  });
});

describe("buildNav", () => {
  it("orders areas and hides the ones a permission gate removes", () => {
    expect(buildNav(manifests).map((area) => area.key)).toEqual(["home", "setup", "billing"]);
    expect(buildNav(manifests, () => false).map((area) => area.key)).toEqual(["home", "setup"]);
  });
});

describe("safeReturnPath", () => {
  const options = { allowedPrefixes: ["/app"], fallback: "/app" };

  it("keeps path, query and hash inside the app", () => {
    expect(safeReturnPath("/app/users?tab=invites#top", options)).toBe("/app/users?tab=invites#top");
  });

  it.each([
    "https://evil.test/app",
    "//evil.test/app",
    "/\\evil.test",
    "javascript:alert(1)",
    "/login",
    "/application",
    "",
    null,
  ])("rejects %s", (from) => {
    expect(safeReturnPath(from, options)).toBe("/app");
  });
});
