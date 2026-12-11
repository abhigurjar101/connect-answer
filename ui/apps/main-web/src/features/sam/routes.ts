import type { FeatureManifest } from "@connect/route-manifest";

/** Sam, the outbound sales employee. Listed under the AI employees area. */
export const samRoutes: FeatureManifest = {
  feature: "sam",
  routes: [
    {
      path: "/app/sam",
      lazy: () => import("./SamPage").then((m) => ({ Component: m.SamPage })),
    },
    {
      // "How Sam works": open before hiring too, from the AI employees page.
      path: "/app/sam/how-it-works",
      lazy: () => import("./GuidePage").then((m) => ({ Component: m.SamGuidePage })),
    },
    {
      // Every client this browser is signed in to (agencies).
      path: "/app/agency",
      lazy: () => import("./AgencyPage").then((m) => ({ Component: m.AgencyPage })),
    },
  ],
};
