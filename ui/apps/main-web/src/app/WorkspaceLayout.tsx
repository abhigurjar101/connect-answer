import { AppShell, type Crumb, type ShellArea } from "@connect/ui-web";
import { useEffect, type ReactNode } from "react";
import { Link, Outlet, useLocation, useNavigate } from "react-router";

import { env } from "../lib/env";
import { workspaceAreas } from "./manifest";
import { useSession } from "./session";
import { UiSwitch } from "./uiMode/UiSwitch";
import { useUiModeEntry } from "./uiMode/useUiMode";
import { WorkspaceProvider, useWorkspace } from "./WorkspaceContext";

/**
 * The client workspace frame: the shared Azure DevOps AppShell from `@connect/ui-web`,
 * with the areas the route manifest declares.
 */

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
  const area = areas.find((item) => item.to === path) ?? areas[0]!;
  return { area, page: null, sub: null };
}

function closed(status: string) {
  return status === "suspended" || status === "archived";
}

function Account() {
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
  const areas = workspaceAreas(canManage);
  const { area, page, sub } = locate(areas, pathname);
  const crumbs: Crumb[] = [
    { label: tenant.name, to: "/app" },
    page ? { label: area.label, to: area.to } : { label: area.label },
    ...(page ? [sub ? { label: page.label, to: page.to } : { label: page.label }] : []),
    ...(sub ? [{ label: sub }] : []),
  ];

  return (
    <Frame
      crumbs={crumbs}
      side={{
        project: <Project />,
        label: "Workspace",
        areas,
        current: area.key,
        hideAreas: closed(tenant.lifecycle_status),
        markOpenRow: true,
      }}
    >
      <OpenTenant />
    </Frame>
  );
}

function Frame({
  crumbs,
  side,
  children,
}: {
  crumbs?: Crumb[];
  side?: Parameters<typeof AppShell>[0]["side"];
  children: ReactNode;
}) {
  return (
    <AppShell
      homeHref={`${env.marketingUrl}/`}
      crumbs={crumbs}
      account={<Account />}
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
  );
}
