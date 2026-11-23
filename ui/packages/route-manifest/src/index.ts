/**
 * Route manifest (blueprint chapter 12 §1, decision 009).
 *
 * A feature declares its routes once: path, lazy page, permission, breadcrumb and nav
 * entry. Each portal builds its React Router data-mode router from the manifest and its
 * side navigation from the same entries, so the two cannot drift apart.
 */
import type { ComponentType, ReactNode } from "react";
import type { LazyRouteFunction, RouteObject } from "react-router";

export interface NavEntry {
  /** Stable key; also the `data-area` the shell uses for the icon tile colour. */
  key: string;
  label: string;
  icon?: ComponentType<{ size?: number; strokeWidth?: number; "aria-hidden"?: boolean }>;
  order: number;
  /** Pages listed under this area while it is open. */
  pages?: { to: string; label: string }[];
  /** Permission code from `@connect/permissions`; the API still enforces it. */
  permission?: string;
}

export interface RouteHandle {
  /** The breadcrumb label for this route. */
  crumb?: string;
  /** Owning feature, for telemetry. */
  feature?: string;
  permission?: string;
}

export interface FeatureRoute {
  /** Absolute path, e.g. `/app/users`. `index: true` marks the parent's index route. */
  path?: string;
  index?: boolean;
  lazy?: LazyRouteFunction<RouteObject>;
  element?: ReactNode;
  handle?: RouteHandle;
  nav?: NavEntry & { to?: string };
  children?: FeatureRoute[];
}

export interface FeatureManifest {
  feature: string;
  routes: FeatureRoute[];
}

function toRoute(route: FeatureRoute, feature: string): RouteObject {
  const handle = { feature, ...route.handle };
  const children = route.children?.map((child) => toRoute(child, feature));
  if (route.index) {
    return { index: true, lazy: route.lazy, element: route.element, handle } as RouteObject;
  }
  return { path: route.path, lazy: route.lazy, element: route.element, handle, children } as RouteObject;
}

/** The route objects for `createBrowserRouter`, in manifest order. */
export function buildRoutes(manifests: FeatureManifest[]): RouteObject[] {
  return manifests.flatMap((manifest) => manifest.routes.map((route) => toRoute(route, manifest.feature)));
}

export interface NavArea extends NavEntry {
  to: string;
}

/** The side navigation: every route with a `nav` entry, filtered by permission, in order. */
export function buildNav(
  manifests: FeatureManifest[],
  can: (permission: string) => boolean = () => true,
): NavArea[] {
  const areas: NavArea[] = [];
  const visit = (routes: FeatureRoute[]) => {
    for (const route of routes) {
      if (route.nav) {
        const to = route.nav.to ?? route.path;
        if (to && (!route.nav.permission || can(route.nav.permission))) {
          areas.push({ ...route.nav, to });
        }
      }
      if (route.children) visit(route.children);
    }
  };
  manifests.forEach((manifest) => visit(manifest.routes));
  return areas.sort((a, b) => a.order - b.order);
}

/**
 * Where to go after signing in. Keeps path, query and hash; rejects anything that could
 * leave the site (`//evil`, `https://…`, `/\evil`) or falls outside the allowed prefixes.
 */
export function safeReturnPath(
  from: string | null | undefined,
  options: { allowedPrefixes: string[]; fallback: string },
): string {
  if (!from || typeof from !== "string") return options.fallback;
  if (!from.startsWith("/") || from.startsWith("//") || from.startsWith("/\\")) {
    return options.fallback;
  }
  for (let index = 0; index < from.length; index += 1) {
    if (from.charCodeAt(index) < 0x20) return options.fallback;
  }
  let parsed: URL;
  try {
    parsed = new URL(from, "https://same-origin.invalid");
  } catch {
    return options.fallback;
  }
  if (parsed.origin !== "https://same-origin.invalid") return options.fallback;
  const allowed = options.allowedPrefixes.some(
    (prefix) => parsed.pathname === prefix || parsed.pathname.startsWith(`${prefix}/`),
  );
  if (!allowed) return options.fallback;
  return `${parsed.pathname}${parsed.search}${parsed.hash}`;
}
