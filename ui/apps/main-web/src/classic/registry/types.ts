import type { PermissionCode } from "@connect/permissions";
import type { ComponentType } from "react";

/**
 * The classic module registry contract. Each module lives in
 * `src/classic/modules/<module>/index.ts` and default-exports `defineClassicModule({...})`.
 * The registry finds every module by that file name, so builders never edit a shared file.
 * See `src/classic/README.md`.
 */

export type ClassicIcon = ComponentType<{ size?: number; strokeWidth?: number; "aria-hidden"?: boolean }>;

/** One entry of the classic left menu. */
export interface ClassicNavItem {
  /** Stable id, the old navigation config's id where there is one (e.g. `billing`). */
  id: string;
  /** The label, as the old menu shows it. */
  title: string;
  icon?: ClassicIcon;
  /** Position in the old menu. Top-level items and the items of one group sort by it. */
  order: number;
  /** Where it goes: an absolute classic path (`/classic/...`). Omit for a group. */
  to?: string;
  /** A collapsable group (like the old "Dashboard" and "Report"): it has no `to`; items
   *  name it in their `parent`. Any module may own a group; others may add to it. */
  group?: boolean;
  /** The id of the group this item sits in. */
  parent?: string;
  /** Hidden when the signed-in person is known to lack this permission. The API still
   *  checks every call; with no snapshot of the person's permissions the item shows. */
  permission?: PermissionCode;
  /** Only owners and administrators see it. */
  manageOnly?: boolean;
  /** Registered (its page works by URL) but not shown, as the old menu hid it. */
  hidden?: boolean;
}

/** One classic page. Its title and breadcrumb are shown by the shell. */
export interface ClassicPage {
  /** Absolute path under `/classic`, React Router syntax (`/classic/billing/:claimId`). */
  path: string;
  /** The title bar text, as the old page shows it. */
  title: string;
  /** The breadcrumb before the title: labels, optionally with a classic path. */
  crumbs?: { label: string; to?: string }[];
  /** The page. Prefer `lazy` so each module loads on first use. */
  lazy?: () => Promise<ComponentType>;
  component?: ComponentType;
  /** The new UI's equivalent page, with the same `:params` (`/app/claims/:claimId`). The
   *  "New look" switch uses it to keep the person on the same record. */
  newPath?: string;
  /** Shown when the page renders its own frame (no title bar or breadcrumb from the shell). */
  bare?: boolean;
}

export interface ClassicModule {
  /** The folder name under `src/classic/modules/`. */
  id: string;
  /** Who builds it (the builder's name in the plan), for the README map and tests. */
  builder: string;
  nav: ClassicNavItem[];
  pages: ClassicPage[];
}

/** Declares a classic module. A typed identity: it only checks the shape. */
export function defineClassicModule(module: ClassicModule): ClassicModule {
  return module;
}
