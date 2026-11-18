import { buildRoutes } from "@connect/route-manifest";
import { RouteError } from "@connect/ui-web";
import { useEffect } from "react";
import { createBrowserRouter, Navigate, type RouteObject } from "react-router";

import { homeRoutes } from "../features/home/routes";
import { env } from "../lib/env";

/**
 * marketing-web routes (React Router data mode). No tenant session here. The account
 * pages that used to share these paths (`/login`, `/register`, ...) now live in main-web,
 * and so do `/app` and `/admin`'s neighbours; old links are sent on.
 */
const movedToMainWeb = [
  "/login",
  "/register",
  "/verify-email",
  "/forgot-password",
  "/reset-password",
  "/accept-invite",
  "/app/*",
];

/** Keeps path, query and hash: emailed links carry their token after `#`. */
function SendTo({ origin }: { origin: string }) {
  useEffect(() => {
    const { pathname, search, hash } = window.location;
    window.location.replace(`${origin}${pathname}${search}${hash}`);
  }, [origin]);
  return null;
}

export const routes: RouteObject[] = [
  {
    errorElement: <RouteError />,
    children: [
      ...buildRoutes([homeRoutes]),
      ...movedToMainWeb.map((path) => ({ path, element: <SendTo origin={env.mainUrl} /> })),
      { path: "/admin/*", element: <SendTo origin={env.adminUrl} /> },
      { path: "*", element: <Navigate to="/" replace /> },
    ],
  },
];

export function createRouter() {
  return createBrowserRouter(routes);
}
