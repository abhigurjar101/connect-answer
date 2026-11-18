import type { FeatureManifest } from "@connect/route-manifest";

/** The public site. The website chat (concierge) is mounted by these pages. */
export const homeRoutes: FeatureManifest = {
  feature: "home",
  routes: [
    {
      path: "/",
      lazy: () => import("./HomePage").then((m) => ({ Component: m.HomePage })),
    },
    {
      path: "/platform",
      lazy: () => import("./pages").then((m) => ({ Component: m.PlatformPage })),
    },
    {
      path: "/ai-employees",
      lazy: () => import("./pages").then((m) => ({ Component: m.EmployeesPage })),
    },
    {
      path: "/customers",
      lazy: () => import("./pages").then((m) => ({ Component: m.CustomersPage })),
    },
    {
      path: "/company",
      lazy: () => import("./pages").then((m) => ({ Component: m.CompanyPage })),
    },
  ],
};
