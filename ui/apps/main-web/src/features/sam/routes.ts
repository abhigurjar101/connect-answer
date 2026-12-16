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
      // Every client this browser is signed in to (agencies).
      path: "/app/agency",
      lazy: () => import("./AgencyPage").then((m) => ({ Component: m.AgencyPage })),
    },
    {
      path: "/app/imports",
      handle: { crumb: "Document Imports" },
      lazy: () =>
        import("../importing/ImportsWorkbenchPage").then((m) => ({
          Component: m.ImportsWorkbenchPage,
        })),
    },
  ],
};
