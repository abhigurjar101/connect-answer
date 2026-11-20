import { buildRoutes } from "@connect/route-manifest";
import { RouteError, SendTo } from "@connect/ui-web";
import { createBrowserRouter, Navigate, type RouteObject } from "react-router";

import { adminRoutes } from "../features/admin/routes";
import { env } from "../lib/env";
import { StaffLayout } from "./StaffLayout";

/** Client paths that belong to main-web; a client who lands here is sent on. */
const mainWebPaths = [
  "/app",
  "/app/*",
  "/login",
  "/register",
  "/verify-email",
  "/forgot-password",
  "/reset-password",
  "/accept-invite",
];

/**
 * admin-web routes (React Router data mode). Paths keep the `/admin` prefix: it is the
 * Entra redirect URI already registered, and every staff bookmark keeps working.
 */
export const routes: RouteObject[] = [
  {
    errorElement: <RouteError homeHref="/admin" />,
    children: [
      { path: "/", element: <Navigate to="/admin" replace /> },
      { path: "/admin", element: <StaffLayout />, children: buildRoutes([adminRoutes]) },
      ...mainWebPaths.map((path) => ({ path, element: <SendTo origin={env.mainUrl} /> })),
      { path: "*", element: <Navigate to="/admin" replace /> },
    ],
  },
];

export function createRouter() {
  return createBrowserRouter(routes);
}
