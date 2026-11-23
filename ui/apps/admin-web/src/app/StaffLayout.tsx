import { buildNav } from "@connect/route-manifest";
import { AppShell, type ShellArea } from "@connect/ui-web";
import { useEffect, useState } from "react";
import { Outlet, useLocation } from "react-router";

import { listAlerts } from "../features/admin/api";
import { adminRoutes } from "../features/admin/routes";
import { env } from "../lib/env";
import { LOCAL_ROLES, StaffProvider, useStaff } from "./staffAuth";

const roleNames: Record<string, string> = {
  "Staff.SuperAdmin": "Super admin",
  "Staff.Admin": "Admin",
  "Staff.Support": "Support",
  "Staff.Billing": "Billing",
};

const navEntries = buildNav([adminRoutes]);

/** The area a path belongs to. An organization's own page belongs to Organizations. */
function locate<T extends { to: string }>(areas: T[], pathname: string): T {
  const path = pathname.replace(/\/+$/, "");
  return areas.slice(1).find((area) => path === area.to || path.startsWith(`${area.to}/`)) ?? areas[0]!;
}

/** How many alerts are open, shown beside the Notifications link. */
function OpenAlerts() {
  const { status, call } = useStaff();
  const { pathname } = useLocation();
  const [count, setCount] = useState(0);

  useEffect(() => {
    if (status !== "signed_in") return undefined;
    let current = true;
    listAlerts(call, "open", { limit: 1, offset: 0 })
      .then((found) => {
        if (current) setCount(found.total);
      })
      .catch(() => undefined);
    return () => {
      current = false;
    };
    // Checked again on each page change, so the number follows what staff do.
  }, [status, call, pathname]);

  if (count === 0) return null;
  return (
    <span className="ad-badge">
      {count}
      <span className="visually-hidden"> open</span>
    </span>
  );
}

function Who() {
  const { status, mode, me, signOut, localRole, setLocalRole } = useStaff();
  if (mode === "local") {
    return (
      <div className="ad-who">
        <label htmlFor="local-staff-role">Local staff sign-in</label>
        <select id="local-staff-role" value={localRole} onChange={(event) => setLocalRole(event.target.value)}>
          {LOCAL_ROLES.map((role) => (
            <option key={role} value={role}>
              {roleNames[role] ?? role}
            </option>
          ))}
        </select>
      </div>
    );
  }
  if (status !== "signed_in" || !me) return null;
  const role = me.roles.map((name) => roleNames[name]).find(Boolean) ?? "Staff";
  return (
    <div className="ad-who">
      <strong>{me.email}</strong>
      <span>{role}</span>
      <button type="button" onClick={signOut}>
        Sign out
      </button>
    </div>
  );
}

function Gate() {
  const { status, mode, signIn } = useStaff();
  if (status === "signed_in") return <Outlet />;
  const text: Record<string, string> = {
    loading: "Checking your staff sign-in...",
    signed_out: "Sign in with your Connect Answer Microsoft account to continue.",
    not_staff:
      "Your account is signed in but has no staff role. Ask an administrator to assign one in Entra.",
    unconfigured: "Staff sign-in is not set up for this site yet.",
    unreachable: "We couldn't reach the server. Check your connection and reload.",
  };
  return (
    <div className="ad-card ad-card-pad">
      <h1>Staff portal</h1>
      <p className="ad-sub" role="status">
        {text[status] ?? ""}
      </p>
      {status === "signed_out" && mode === "entra" ? (
        <p>
          <button type="button" className="ad-button" onClick={signIn}>
            Sign in with Microsoft
          </button>
        </p>
      ) : null}
    </div>
  );
}

function Frame() {
  const { pathname } = useLocation();
  const areas: ShellArea[] = navEntries.map((entry) => ({
    key: entry.key,
    label: entry.label,
    to: entry.to,
    icon: entry.icon!,
    badge: entry.key === "notifications" ? <OpenAlerts /> : undefined,
  }));
  const here = locate(areas, pathname);
  const deeper = pathname.replace(/\/+$/, "") !== here.to;

  return (
    <AppShell
      homeHref={`${env.marketingUrl}/`}
      crumbs={[
        { label: "Staff", to: "/admin" },
        deeper ? { label: here.label, to: here.to } : { label: here.label },
        ...(deeper ? [{ label: "Details" }] : []),
      ]}
      account={<Who />}
      side={{
        project: (
          <>
            <span className="az-project-tile" aria-hidden="true">
              S
            </span>
            <strong>Staff portal</strong>
          </>
        ),
        label: "Staff",
        areas,
        current: here.key,
      }}
      mainClassName="az-staff"
    >
      <Gate />
    </AppShell>
  );
}

/** The staff portal: the same AppShell as the client workspace, with the staff areas. */
export function StaffLayout() {
  useEffect(() => {
    document.title = "Staff | Connect Answer";
  }, []);
  return (
    <StaffProvider>
      <Frame />
    </StaffProvider>
  );
}
