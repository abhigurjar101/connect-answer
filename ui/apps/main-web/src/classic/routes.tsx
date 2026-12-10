import { Navigate, type RouteObject } from "react-router";

import { classicModules } from "./registry";
import { allPages, CLASSIC_HOME, CLASSIC_ROOT } from "./registry/registry";
import type { ClassicPage } from "./registry/types";

/** What the shell reads from a matched route: the page's title, breadcrumb and frame. */
export interface ClassicHandle {
  classicPage: Pick<ClassicPage, "path" | "title" | "crumbs" | "bare">;
}

function toRoute(page: ClassicPage): RouteObject {
  const handle: ClassicHandle = {
    classicPage: { path: page.path, title: page.title, crumbs: page.crumbs, bare: page.bare },
  };
  if (page.lazy) {
    const load = page.lazy;
    return { path: page.path, handle, lazy: async () => ({ Component: await load() }) };
  }
  const Page = page.component!;
  return { path: page.path, handle, element: <Page /> };
}

/** The `/classic` route: the classic shell, every registered page, and the home page for
 *  `/classic` itself and any classic path nobody registered. */
export function classicRoute(): RouteObject {
  return {
    path: CLASSIC_ROOT,
    lazy: () => import("./shell/ClassicLayout").then((m) => ({ Component: m.ClassicLayout })),
    children: [
      { index: true, element: <Navigate to={CLASSIC_HOME} replace /> },
      ...allPages(classicModules).map(toRoute),
      { path: `${CLASSIC_ROOT}/*`, element: <Navigate to={CLASSIC_HOME} replace /> },
    ],
  };
}
