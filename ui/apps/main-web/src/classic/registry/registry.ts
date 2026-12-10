import { generatePath, matchPath } from "react-router";

import type { ClassicModule, ClassicNavItem, ClassicPage } from "./types";

/**
 * Pure functions over a list of classic modules: checking them, the menu tree, the page
 * lookup and the route map between the new and the classic UI. `index.ts` feeds them the
 * modules found on disk; tests feed them their own.
 */

export const CLASSIC_ROOT = "/classic";
export const CLASSIC_HOME = "/classic/dashboard/user";
export const NEW_HOME = "/app";

/** What is wrong with a set of modules: duplicate ids or paths, paths outside `/classic`,
 *  items under a group nobody declared. Empty when all is well. */
export function problems(modules: ClassicModule[]): string[] {
  const found: string[] = [];
  const moduleIds = new Set<string>();
  const navIds = new Map<string, string>();
  const paths = new Map<string, string>();
  const groups = new Set<string>();
  for (const module of modules) {
    if (moduleIds.has(module.id)) found.push(`module ${module.id} is declared twice`);
    moduleIds.add(module.id);
    for (const item of module.nav) {
      const owner = navIds.get(item.id);
      if (owner) found.push(`menu item ${item.id} is declared by ${owner} and ${module.id}`);
      navIds.set(item.id, module.id);
      if (item.group) groups.add(item.id);
      if (item.group && item.to) found.push(`group ${item.id} has a path; groups only hold items`);
      if (!item.group && !item.to) found.push(`menu item ${item.id} has no path`);
      if (item.to && !item.to.startsWith(`${CLASSIC_ROOT}/`)) {
        found.push(`menu item ${item.id} goes outside ${CLASSIC_ROOT}: ${item.to}`);
      }
    }
    for (const page of module.pages) {
      const owner = paths.get(page.path);
      if (owner) found.push(`page ${page.path} is declared by ${owner} and ${module.id}`);
      paths.set(page.path, module.id);
      if (!page.path.startsWith(`${CLASSIC_ROOT}/`)) {
        found.push(`page ${page.path} is outside ${CLASSIC_ROOT}`);
      }
      if (!page.lazy && !page.component) found.push(`page ${page.path} has nothing to show`);
    }
  }
  for (const module of modules) {
    for (const item of module.nav) {
      if (item.parent && !groups.has(item.parent)) {
        found.push(`menu item ${item.id} sits in ${item.parent}, which is not a group`);
      }
    }
  }
  return found;
}

export interface NavNode extends ClassicNavItem {
  children: NavNode[];
}

export interface NavAccess {
  /** False when the person is known to lack the permission. */
  can: (permission: string) => boolean;
  canManage: boolean;
}

const byOrder = (a: ClassicNavItem, b: ClassicNavItem) => a.order - b.order || a.title.localeCompare(b.title);

/** The classic left menu: groups with their items, in the old order, without what the person
 *  may not see. A group left with no items is dropped. */
export function navTree(modules: ClassicModule[], access: NavAccess): NavNode[] {
  const visible = (item: ClassicNavItem) =>
    !item.hidden &&
    (!item.manageOnly || access.canManage) &&
    (!item.permission || access.can(item.permission));
  const items = modules.flatMap((module) => module.nav).filter(visible);
  const top = items
    .filter((item) => !item.parent)
    .sort(byOrder)
    .map((item): NavNode => ({
      ...item,
      children: items
        .filter((child) => child.parent === item.id)
        .sort(byOrder)
        .map((child) => ({ ...child, children: [] })),
    }));
  return top.filter((node) => !node.group || node.children.length > 0);
}

export function allPages(modules: ClassicModule[]): ClassicPage[] {
  return modules.flatMap((module) => module.pages);
}

/** Static segments count more, so `/a/new` wins over `/a/:id`. */
function weight(path: string): number {
  return path.split("/").reduce((sum, part) => sum + (part.startsWith(":") ? 1 : part === "*" ? 0 : 3), 0);
}

function translate(
  pathname: string,
  pairs: { from: string; to: string }[],
): string | null {
  const clean = pathname.replace(/\/+$/, "") || "/";
  let best: { to: string; score: number } | null = null;
  for (const pair of pairs) {
    const match = matchPath({ path: pair.from, end: true }, clean);
    if (!match) continue;
    const score = weight(pair.from);
    if (!best || score > best.score) {
      best = { to: generatePath(pair.to, match.params as Record<string, string>), score };
    }
  }
  return best?.to ?? null;
}

export interface RouteMap {
  /** The classic page for a new-UI path, or null when there is none. */
  toClassic: (pathname: string) => string | null;
  /** The new-UI page for a classic path, or null when there is none. */
  toNew: (pathname: string) => string | null;
}

export function routeMap(modules: ClassicModule[]): RouteMap {
  const pairs = allPages(modules)
    .filter((page) => page.newPath)
    .map((page) => ({ classic: page.path, next: page.newPath! }));
  const toClassic = pairs.map((pair) => ({ from: pair.next, to: pair.classic }));
  const toNew = pairs.map((pair) => ({ from: pair.classic, to: pair.next }));
  return {
    toClassic: (pathname) => translate(pathname, toClassic),
    toNew: (pathname) => translate(pathname, toNew),
  };
}

/** The menu item that best owns a path: the longest `to` that the path starts with. */
export function activeItem(tree: NavNode[], pathname: string): NavNode | null {
  let best: NavNode | null = null;
  const visit = (nodes: NavNode[]) => {
    for (const node of nodes) {
      if (node.to && (pathname === node.to || pathname.startsWith(`${node.to}/`))) {
        if (!best || node.to.length > (best.to?.length ?? 0)) best = node;
      }
      visit(node.children);
    }
  };
  visit(tree);
  return best;
}
