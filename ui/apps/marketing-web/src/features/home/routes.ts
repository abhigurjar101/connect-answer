import type { FeatureManifest } from "@connect/route-manifest";

/** The public site. */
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
      path: "/customers",
      lazy: () => import("./pages").then((m) => ({ Component: m.CustomersPage })),
    },
  ],
};
