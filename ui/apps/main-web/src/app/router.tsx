import { buildRoutes } from "@connect/route-manifest";
import { RouteError } from "@connect/ui-web";
import { createBrowserRouter, Navigate, type RouteObject } from "react-router";

import { publicManifests, workspaceManifests } from "./manifest";
import { RequireSession } from "./RequireSession";
import { WorkspaceLayout } from "./WorkspaceLayout";

/**
 * main-web routes (React Router data mode). Paths keep the `/app` prefix the single app
 * used, so every link, bookmark and email link still works; `/` opens the workspace.
 */
export const routes: RouteObject[] = [
  {
    errorElement: <RouteError homeHref="/app" />,
    children: [
      { path: "/", element: <Navigate to="/app" replace /> },
      ...buildRoutes(publicManifests),
      {
        element: <RequireSession />,
        children: [
          {
            path: "/app",
            element: <WorkspaceLayout />,
            children: buildRoutes(workspaceManifests),
          },
        ],
      },
      { path: "*", element: <Navigate to="/app" replace /> },
    ],
  },
];

export function createRouter() {
  return createBrowserRouter(routes);
}
