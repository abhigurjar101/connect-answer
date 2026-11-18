import { buildRoutes } from "@connect/route-manifest";
import { RouteError } from "@connect/ui-web";
import { createBrowserRouter, Navigate, type RouteObject } from "react-router";

import { adminRoutes } from "../features/admin/routes";
import { StaffLayout } from "./StaffLayout";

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
      { path: "*", element: <Navigate to="/admin" replace /> },
    ],
  },
];

export function createRouter() {
  return createBrowserRouter(routes);
}
