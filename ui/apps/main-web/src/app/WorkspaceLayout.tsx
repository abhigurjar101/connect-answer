import {
  AppShell,
  CommandPalette,
  ThemeProvider,
  ThemeToggle,
  useCommandPaletteShortcut,
  useTheme,
  type Command,
  type Crumb,
  type ShellArea,
} from "@connect/ui-web";
import { Search } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Link, Outlet, useLocation, useNavigate } from "react-router";

import { classicModules } from "../classic/registry";
import { navTree } from "../classic/registry/registry";
import { env } from "../lib/env";
import { useAccess } from "./access";
import { workspaceAreas, workspaceManifests } from "./manifest";
import { appPaths, menuAreas } from "./menu";
import { useSession } from "./session";
import { UiSwitch } from "./uiMode/UiSwitch";
import { useUiModeEntry } from "./uiMode/useUiMode";
import { WorkspaceProvider, useWorkspace } from "./WorkspaceContext";

/**
 * The client workspace frame: the shared AppShell from `@connect/ui-web` with the classic
 * menu's placement (decision D-06, see `menu.ts`), the theme (following the computer until a
 * person chooses), and a Ctrl+K palette of every page in the menu.
 */

const CLASSIC_PAGES = classicModules.flatMap((module) => module.pages);
const BUILT = appPaths(workspaceManifests);

/**
 * The area and page a path belongs to. The home path belongs to no other area. A path under
 * a page (`/app/users/{id}/permissions`) belongs to that page, and `sub` names the last part.
 */
function locate(areas: ShellArea[], pathname: string) {
  const path = pathname.replace(/\/+$/, "") || "/app";
  for (const area of areas) {
    const page = area.pages?.find((item) => item.to === path);
    if (page) return { area, page, sub: null };
  }
  for (const area of areas) {
    const page = area.pages?.find((item) => item.to !== "/app" && path.startsWith(`${item.to}/`));
    if (page) {
      const last = path.split("/").pop() ?? "";
      return { area, page, sub: last.charAt(0).toUpperCase() + last.slice(1) };
    }
  }
  // A page outside the menu (the kit, a deep link) marks no area.
  return { area: areas.find((item) => item.to === path), page: null, sub: null };
}

function closed(status: string) {
  return status === "suspended" || status === "archived";
}

function Account({ tools }: { tools?: ReactNode }) {
  const navigate = useNavigate();
  const { session, signOut } = useSession();
  const email = session?.user.email ?? "";

  const leave = async () => {
    try {
      await signOut();
      // The browser is already on its way to the BFF's logout URL.
      return;
    } catch {
      // Even if the call failed, this device stops showing the workspace.
    }
    void navigate("/login", { replace: true });
  };

  return (
    <div className="az-user">
      {tools}
      <ThemeToggle />
      <UiSwitch shell="new" />
      <Link className="az-user-link" to="/app/account/security" title="Your account">
        <span className="az-user-email">{email}</span>
        <span className="az-avatar" aria-hidden="true">
          {email.charAt(0).toUpperCase()}
        </span>
      </Link>
      <button type="button" onClick={() => void leave()}>
        Sign out
      </button>
    </div>
  );
}

function Project() {
  const { tenant, tenants, select } = useWorkspace();
  return (
    <>
      <span className="az-project-tile" aria-hidden="true">
        {tenant.name.charAt(0).toUpperCase()}
      </span>
      {tenants.length > 1 ? (
        <select aria-label="Organization" value={tenant.id} onChange={(event) => select(event.target.value)}>
          {tenants.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </select>
      ) : (
        <strong>{tenant.name}</strong>
      )}
    </>
  );
}

/** A suspended or archived organization is listed but closed: the API refuses it. */
function OpenTenant() {
  const { tenant } = useWorkspace();
  if (closed(tenant.lifecycle_status)) {
    return (
      <section className="panel">
        <h1>{tenant.name}</h1>
        <p className="ws-banner" role="status">
          <strong>
            This organization is {tenant.lifecycle_status === "suspended" ? "suspended" : "closed"}.
          </strong>{" "}
          Contact us at sales@connectanswer.com to talk about restoring access.
        </p>
      </section>
    );
  }
  return <Outlet />;
}

function Inside() {
  const { tenant, canManage } = useWorkspace();
  const { pathname } = useLocation();
  useUiModeEntry("new");
  const access = useAccess();
  const areas = menuAreas(navTree(classicModules, access), workspaceAreas(canManage), CLASSIC_PAGES, BUILT, access.hasModule);
  const [palette, setPalette] = useState(false);
  useCommandPaletteShortcut(setPalette);
  const { area, page, sub } = locate(areas, pathname);
  const crumbs: Crumb[] = [
    { label: tenant.name, to: "/app" },
    ...(area ? [page ? { label: area.label, to: area.to } : { label: area.label }] : []),
    ...(page ? [sub ? { label: page.label, to: page.to } : { label: page.label }] : []),
    ...(sub ? [{ label: sub }] : []),
  ];

  return (
    <Frame
      crumbs={crumbs}
      tools={
        <button type="button" onClick={() => setPalette(true)} aria-label="Find a page (Ctrl+K)" title="Find a page (Ctrl+K)">
          <Search size={18} aria-hidden />
        </button>
      }
      side={{
        project: <Project />,
        label: "Main menu",
        areas,
        current: area?.key ?? "",
        hideAreas: closed(tenant.lifecycle_status),
        markOpenRow: true,
      }}
    >
      <OpenTenant />
      <Palette open={palette} onOpenChange={setPalette} areas={areas} />
    </Frame>
  );
}

/** Every page in the menu, and the theme choices. */
function Palette({ open, onOpenChange, areas }: { open: boolean; onOpenChange: (open: boolean) => void; areas: ShellArea[] }) {
  const navigate = useNavigate();
  const { setPreference } = useTheme();
  const seen = new Set<string>();
  const pages: Command[] = areas
    // A group's own link is its first page, so a group is listed by its pages.
    .flatMap((area) => (area.pages?.length ? area.pages.map((page) => ({ to: page.to, label: `${area.label}: ${page.label}` })) : [{ to: area.to, label: area.label }]))
    .filter((page) => page.to && !seen.has(page.to) && seen.add(page.to))
    .map((page) => ({ id: page.to, label: page.label, group: "Go to", run: () => void navigate(page.to) }));
  const themes: Command[] = [
    { id: "theme-system", label: "Theme: follow the system", group: "Theme", run: () => setPreference("system") },
    { id: "theme-light", label: "Theme: light", group: "Theme", run: () => setPreference("light") },
    { id: "theme-dark", label: "Theme: dark", group: "Theme", run: () => setPreference("dark") },
  ];
  return <CommandPalette open={open} onOpenChange={onOpenChange} commands={[...pages, ...themes]} placeholder="Find a page or a setting" />;
}

function Frame({
  crumbs,
  tools,
  side,
  children,
}: {
  crumbs?: Crumb[];
  tools?: ReactNode;
  side?: Parameters<typeof AppShell>[0]["side"];
  children: ReactNode;
}) {
  return (
    <AppShell
      homeHref={`${env.marketingUrl}/`}
      crumbs={crumbs}
      account={<Account tools={tools} />}
      side={side}
      mainClassName="ws-main"
    >
      <div className="ws-page">{children}</div>
    </AppShell>
  );
}

/** The client workspace shell. It is only rendered inside `RequireSession`. */
export function WorkspaceLayout() {
  useEffect(() => {
    document.title = "Workspace | Connect Answer";
  }, []);

  return (
    <ThemeProvider>
      <WorkspaceProvider
        fallback={
          <Frame>
            <section className="panel">
              <h1>No organization yet</h1>
              <p className="lede">
                Your account isn&apos;t linked to an organization. If you were invited, open the
                link in your invitation email.
              </p>
            </section>
          </Frame>
        }
      >
        <Inside />
      </WorkspaceProvider>
    </ThemeProvider>
  );
}
