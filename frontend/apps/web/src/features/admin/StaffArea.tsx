import { useEffect, useState } from "react";
import { Link, Outlet, useLocation } from "react-router-dom";

import logoOnLight from "../home/assets/brand/connect-answer-on-light.svg";
import "../workspace/workspace.css";
import "../workspace/azure.css";
import "./admin.css";
import { listAlerts } from "./api";
import { LOCAL_ROLES, StaffProvider, useStaff } from "./staffAuth";

const roleNames: Record<string, string> = {
  "Staff.SuperAdmin": "Super admin",
  "Staff.Admin": "Admin",
  "Staff.Support": "Support",
  "Staff.Billing": "Billing",
};

interface Area {
  key: string;
  label: string;
  to: string;
  /** A drawing for the area's coloured tile. */
  icon: string;
}

const AREAS: Area[] = [
  {
    key: "organizations",
    label: "Organizations",
    to: "/admin",
    icon: "M3 21h18M5 21V7l7-4 7 4v14M9 9h1M9 13h1M9 17h1M14 9h1M14 13h1M14 17h1",
  },
  {
    key: "notifications",
    label: "Notifications",
    to: "/admin/notifications",
    icon: "M6 9a6 6 0 1 1 12 0c0 6 2 7 2 7H4s2-1 2-7M10 20a2 2 0 0 0 4 0",
  },
  {
    key: "modules",
    label: "Module access",
    to: "/admin/modules",
    icon: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
  },
  {
    key: "billing",
    label: "Billing",
    to: "/admin/billing",
    icon: "M3 7a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7zM3 10h18M7 15h3",
  },
  {
    key: "invitations",
    label: "Invitations",
    to: "/admin/invitations",
    icon: "M3 7l9 6 9-6M5 5h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z",
  },
  {
    key: "roles",
    label: "Roles and permissions",
    to: "/admin/roles",
    icon: "M12 3l8 3v6c0 4.5-3.2 8-8 9-4.8-1-8-4.5-8-9V6l8-3zM9 12l2 2 4-4",
  },
  {
    key: "audit",
    label: "Audit log",
    to: "/admin/audit",
    icon: "M12 8v4l3 2M3.05 11a9 9 0 1 1 .5 4M3 4v7h7",
  },
];

/** The area a path belongs to. An organization's own page belongs to Organizations. */
function locate(pathname: string): Area {
  const path = pathname.replace(/\/+$/, "");
  return (
    AREAS.slice(1).find((area) => path === area.to || path.startsWith(`${area.to}/`)) ?? AREAS[0]!
  );
}

function AreaIcon({ area }: { area: Area }) {
  return (
    <span className="az-hub-icon" data-area={area.key}>
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d={area.icon} />
      </svg>
    </span>
  );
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
        <select
          id="local-staff-role"
          value={localRole}
          onChange={(event) => setLocalRole(event.target.value)}
        >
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
  const [collapsed, setCollapsed] = useState(false);
  const here = locate(pathname);
  const deeper = pathname.replace(/\/+$/, "") !== here.to;

  return (
    <div className="az ad-shell">
      <a className="skip" href="#content">
        Skip to content
      </a>
      <header className="az-top">
        <Link to="/" className="az-brand" aria-label="Connect Answer home">
          <img src={logoOnLight} alt="" width="199" height="46" />
        </Link>
        <nav className="az-crumbs" aria-label="Breadcrumb">
          <ol>
            <li>
              <Link to="/admin">Staff</Link>
            </li>
            <li>
              {deeper ? (
                <Link to={here.to}>{here.label}</Link>
              ) : (
                <span aria-current="page">{here.label}</span>
              )}
            </li>
            {deeper ? (
              <li>
                <span aria-current="page">Details</span>
              </li>
            ) : null}
          </ol>
        </nav>
        <Who />
      </header>
      <div className="az-body">
        <aside className="az-side" data-collapsed={collapsed ? "true" : undefined}>
          <div className="az-project">
            <span className="az-project-tile" aria-hidden="true">
              S
            </span>
            <strong>Staff portal</strong>
          </div>
          <nav aria-label="Staff">
            <ul className="az-hubs">
              {AREAS.map((area) => (
                <li key={area.key}>
                  <Link
                    to={area.to}
                    className="az-hub"
                    aria-current={area.key === here.key ? "page" : undefined}
                    title={collapsed ? area.label : undefined}
                  >
                    <AreaIcon area={area} />
                    <span>{area.label}</span>
                    {area.key === "notifications" ? <OpenAlerts /> : null}
                  </Link>
                </li>
              ))}
            </ul>
          </nav>
          <button
            type="button"
            className="az-collapse"
            onClick={() => setCollapsed((value) => !value)}
            aria-label={collapsed ? "Expand the menu" : "Collapse the menu"}
            aria-expanded={!collapsed}
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
              <path d={collapsed ? "M7 6l6 6-6 6M13 6l6 6-6 6" : "M17 6l-6 6 6 6M11 6l-6 6 6 6"} />
            </svg>
          </button>
        </aside>
        <main id="content" className="ad-main az-main az-staff">
          <Gate />
        </main>
      </div>
    </div>
  );
}

/** The staff portal: the same frame as the client workspace, with the staff areas. */
export function StaffArea() {
  useEffect(() => {
    document.title = "Staff | Connect Answer";
  }, []);
  return (
    <StaffProvider>
      <Frame />
    </StaffProvider>
  );
}
