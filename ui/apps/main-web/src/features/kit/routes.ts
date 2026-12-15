import type { FeatureManifest } from "@connect/route-manifest";

/** `/app/kit`: the component gallery (blueprint 12 §6). Reached by URL; not in the menu. */
export const kitRoutes: FeatureManifest = {
  feature: "kit",
  routes: [
    {
      path: "/app/kit",
      lazy: () => import("./KitPage").then((m) => ({ Component: m.KitPage })),
    },
  ],
};
