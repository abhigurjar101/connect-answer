import { buildNav, type FeatureManifest } from "@connect/route-manifest";
import type { ShellArea } from "@connect/ui-web";

import { authRoutes } from "../features/auth/routes";
import { employeesRoutes } from "../features/employees/routes";
import { kitRoutes } from "../features/kit/routes";
import { samRoutes } from "../features/sam/routes";
import { MANAGE_WORKSPACE, workspaceRoutes } from "../features/workspace/routes";

/** Public pages: no session. */
export const publicManifests: FeatureManifest[] = [authRoutes];

/** Pages inside the `/app` workspace frame. */
export const workspaceManifests: FeatureManifest[] = [workspaceRoutes, employeesRoutes, samRoutes, kitRoutes];

/** The side list for the workspace, from the same manifest as the routes. */
export function workspaceAreas(canManage: boolean): ShellArea[] {
  return buildNav(workspaceManifests, (permission) =>
    permission === MANAGE_WORKSPACE ? canManage : true,
  ).map((entry) => ({
    key: entry.key,
    label: entry.label,
    to: entry.to,
    icon: entry.icon!,
    pages: entry.pages ?? [],
  }));
}
