import type { FeatureManifest, FeatureRoute } from "@connect/route-manifest";
import type { ShellArea } from "@connect/ui-web";
import { Circle } from "lucide-react";

import type { ClassicPage } from "../classic/registry";
import type { NavNode } from "../classic/registry/registry";

/**
 * The `/app` side menu in the classic placement (decision D-06): the classic menu's entries,
 * groups and order, each linking to its `/app` page once that page is built and to the
 * classic page until then (Classic is the bridge). `/app` areas that match a classic entry
 * join it (Setup's pages sit under Admin); the rest follow at the end (AI employees,
 * the subscription, the account).
 */

/** Menu entries that belong to one product module: hidden when the organization lacks it.
 *  shortcut: only clear one-to-one matches; G3's `/me/access` owns the rest. */
export const MODULE_OF: Record<string, string> = { employees: "employees" };

/** Every path the `/app` routes answer (an index route is `/app`). */
export function appPaths(manifests: FeatureManifest[]): Set<string> {
  const paths = new Set<string>(["/app"]);
  const walk = (routes: FeatureRoute[]) => {
    for (const route of routes) {
      if (route.path) paths.add(route.path);
      if (route.children) walk(route.children);
    }
  };
  for (const manifest of manifests) walk(manifest.routes);
  return paths;
}

export function menuAreas(
  tree: NavNode[],
  appAreas: ShellArea[],
  classicPages: ClassicPage[],
  built: Set<string>,
  hasModule: (key: string) => boolean,
): ShellArea[] {
  const link = (to = "") => {
    const next = classicPages.find((page) => page.path === to)?.newPath;
    return next && built.has(next) ? next : to;
  };
  const areas: ShellArea[] = tree.map((node) => {
    const icon = node.icon ?? Circle;
    if (!node.group) return { key: node.id, label: node.title, to: link(node.to), icon };
    const pages = node.children.map((child) => ({ to: link(child.to), label: child.title }));
    return { key: node.id, label: node.title, to: pages[0]?.to ?? "", icon, pages };
  });

  const rest: ShellArea[] = [];
  for (const area of appAreas) {
    const home = areas.find((item) => item.to === area.to || item.pages?.some((page) => page.to === area.to));
    if (!home) {
      rest.push(area);
      continue;
    }
    const known = new Set((home.pages ?? []).map((page) => page.to));
    home.pages = [...(home.pages ?? []), ...(area.pages ?? []).filter((page) => !known.has(page.to))];
  }
  return [...areas, ...rest].filter((area) => !MODULE_OF[area.key] || hasModule(MODULE_OF[area.key]!));
}
