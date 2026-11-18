import { useEffect, useState, type ReactNode } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";

import "../../features/admin/admin.css";
import logoOnLight from "../../features/home/assets/brand/connect-answer-on-light.svg";
import { WorkspaceProvider, useWorkspace } from "../../features/workspace/WorkspaceContext";
import "../../features/workspace/workspace.css";
import "../../features/workspace/azure.css";
import { useSession } from "../providers";

/**
 * The client workspace frame, laid out the way Azure DevOps lays out a project: a slim
 * header with a breadcrumb, a side list of areas where the open area shows its pages,
 * and the page on a grey canvas.
 */

interface Page {
  to: string;
  label: string;
}

interface Area {
  key: string;
  label: string;
  to: string;
  /** A drawing for the area's coloured tile. */
  icon: string;
  pages: Page[];
  adminOnly?: boolean;
}

const AREAS: Area[] = [
  {
    key: "home",
    label: "Overview",
    to: "/app",
    icon: "M3 11l9-8 9 8M5 10v10h5v-6h4v6h5V10",
    pages: [],
  },
  {
    key: "employees",
    label: "AI employees",
    to: "/app/employees",
    icon: "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM2.5 20a6.5 6.5 0 0 1 13 0M16 4.5a3.5 3.5 0 0 1 0 6.5M18 14.5a6.5 6.5 0 0 1 3.5 5.5",
    pages: [
      { to: "/app/employees", label: "Directory" },
      { to: "/app/sam", label: "Sam" },
    ],
  },
  {
    key: "setup",
    label: "Setup",
    to: "/app/setup",
    icon: "M9 11l3 3 8-8M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h9",
    pages: [
      { to: "/app/setup", label: "Checklist" },
      { to: "/app/profile", label: "Organization profile" },
      { to: "/app/branches", label: "Branches" },
      { to: "/app/users", label: "Users" },
    ],
  },
  {
    key: "billing",
    label: "Billing",
    to: "/app/billing",
    icon: "M3 7a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7zM3 10h18M7 15h3",
    pages: [],
    adminOnly: true,
  },
];

/** The area and page a path belongs to. The home path belongs to no other area. */
function locate(pathname: string): { area: Area; page: Page | null } {
  const path = pathname.replace(/\/+$/, "") || "/app";
  for (const area of AREAS) {
    const page = area.pages.find((item) => item.to === path);
    if (page) return { area, page };
  }
  const area = AREAS.find((item) => item.to === path) ?? AREAS[0]!;
  return { area, page: null };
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

function SideNav({ collapsed, onToggle }: { collapsed: boolean; onToggle: () => void }) {
  const { tenant, tenants, select, canManage } = useWorkspace();
  const { pathname } = useLocation();
  const here = locate(pathname).area;
  const closed = tenant.lifecycle_status === "suspended" || tenant.lifecycle_status === "archived";

  return (
    <aside className="az-side" data-collapsed={collapsed ? "true" : undefined}>
      <div className="az-project">
        <span className="az-project-tile" aria-hidden="true">
          {tenant.name.charAt(0).toUpperCase()}
        </span>
        {tenants.length > 1 ? (
          <select
            aria-label="Organization"
            value={tenant.id}
            onChange={(event) => select(event.target.value)}
          >
            {tenants.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        ) : (
          <strong>{tenant.name}</strong>
        )}
      </div>

      {closed ? null : (
        <nav aria-label="Workspace">
          <ul className="az-hubs">
            {AREAS.filter((area) => !area.adminOnly || canManage).map((area) => {
              const open = area.key === here.key;
              return (
                <li key={area.key} data-open={open ? "true" : undefined}>
                  <Link
                    to={area.to}
                    className="az-hub"
                    aria-current={open && area.pages.length === 0 ? "page" : undefined}
                    title={collapsed ? area.label : undefined}
                  >
                    <AreaIcon area={area} />
                    <span>{area.label}</span>
                  </Link>
                  {open && area.pages.length > 0 && !collapsed ? (
                    <ul className="az-pages">
                      {area.pages.map((page) => (
                        <li key={page.to}>
                          <NavLink to={page.to} end>
                            {page.label}
                          </NavLink>
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </li>
              );
            })}
          </ul>
        </nav>
      )}

      <button
        type="button"
        className="az-collapse"
        onClick={onToggle}
        aria-label={collapsed ? "Expand the menu" : "Collapse the menu"}
        aria-expanded={!collapsed}
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
          <path d={collapsed ? "M7 6l6 6-6 6M13 6l6 6-6 6" : "M17 6l-6 6 6 6M11 6l-6 6 6 6"} />
        </svg>
      </button>
    </aside>
  );
}

function Breadcrumb() {
  const { tenant } = useWorkspace();
  const { pathname } = useLocation();
  const { area, page } = locate(pathname);
  return (
    <nav className="az-crumbs" aria-label="Breadcrumb">
      <ol>
        <li>
          <Link to="/app">{tenant.name}</Link>
        </li>
        <li>
          {page ? <Link to={area.to}>{area.label}</Link> : <span aria-current="page">{area.label}</span>}
        </li>
        {page ? (
          <li>
            <span aria-current="page">{page.label}</span>
          </li>
        ) : null}
      </ol>
    </nav>
  );
}

/** A suspended or archived organization is listed but closed: the API refuses it. */
function OpenTenant() {
  const { tenant } = useWorkspace();
  if (tenant.lifecycle_status === "suspended" || tenant.lifecycle_status === "archived") {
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

function Shell({ inside, children }: { inside: boolean; children: ReactNode }) {
  const navigate = useNavigate();
  const { session, signOut } = useSession();
  const [collapsed, setCollapsed] = useState(false);
  const email = session?.user.email ?? "";

  const leave = async () => {
    await signOut();
    void navigate("/login", { replace: true });
  };

  return (
    <div className="az ad-shell">
      <a className="skip" href="#content">
        Skip to content
      </a>
      <header className="az-top">
        <Link to="/" className="az-brand" aria-label="Connect Answer home">
          <img src={logoOnLight} alt="" width="199" height="46" />
        </Link>
        {inside ? <Breadcrumb /> : <span />}
        <div className="az-user">
          <span className="az-user-email">{email}</span>
          <span className="az-avatar" aria-hidden="true">
            {email.charAt(0).toUpperCase()}
          </span>
          <button type="button" onClick={() => void leave()}>
            Sign out
          </button>
        </div>
      </header>
      <div className="az-body">
        {inside ? (
          <SideNav collapsed={collapsed} onToggle={() => setCollapsed((value) => !value)} />
        ) : null}
        <main id="content" className="ad-main ws-main az-main">
          <div className="ws-page">{children}</div>
        </main>
      </div>
    </div>
  );
}

/** The client workspace shell. It is only rendered inside `RequireSession`. */
export function AreaLayout() {
  useEffect(() => {
    document.title = "Workspace | Connect Answer";
  }, []);

  return (
    <WorkspaceProvider
      fallback={
        <Shell inside={false}>
          <section className="panel">
            <h1>No organization yet</h1>
            <p className="lede">
              Your account isn&apos;t linked to an organization. If you were invited, open the
              link in your invitation email.
            </p>
          </section>
        </Shell>
      }
    >
      <Shell inside>
        <OpenTenant />
      </Shell>
    </WorkspaceProvider>
  );
}
