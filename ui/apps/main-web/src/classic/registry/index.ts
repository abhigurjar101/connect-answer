import { problems, routeMap } from "./registry";
import type { ClassicModule } from "./types";

/**
 * Every classic module on disk: `src/classic/modules/<module>/index.ts`, default export.
 * Adding a module is adding its folder; no shared file changes.
 */
const found = import.meta.glob<ClassicModule>("../modules/*/index.ts", { eager: true, import: "default" });

export const classicModules: ClassicModule[] = Object.keys(found)
  .sort()
  .map((file) => found[file]!);

const wrong = problems(classicModules);
if (wrong.length) {
  throw new Error(`The classic module registry is inconsistent:\n- ${wrong.join("\n- ")}`);
}

/** Between the new and the classic UI, for the "New look" switch. */
export const classicRouteMap = routeMap(classicModules);

export { CLASSIC_HOME, CLASSIC_ROOT, NEW_HOME } from "./registry";
export { defineClassicModule } from "./types";
export type { ClassicIcon, ClassicModule, ClassicNavItem, ClassicPage } from "./types";
