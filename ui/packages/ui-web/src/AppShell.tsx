import { ChevronsLeft, ChevronsRight } from "lucide-react";
import { useState, type ComponentType, type ReactNode } from "react";
import { Link, NavLink } from "react-router";

import logoOnDark from "./brand/connect-answer-on-dark.svg";
import logoOnLight from "./brand/connect-answer-on-light.svg";

/**
 * The one app frame for main-web and admin-web, laid out the way Azure DevOps lays out a
 * project (adoption plan D3): a slim white header with a breadcrumb, a grey side list of
 * areas with coloured icon tiles where the open area shows its pages, a collapse
 * button, and the page on a grey canvas. Styles: `@connect/ui-web/shell.css`.
 */

export interface ShellPage {
  to: string;
  label: string;
}

export interface ShellArea {
  /** Also the `data-area` that picks the icon tile colour in shell.css. */
  key: string;
  label: string;
  to: string;
  icon: ComponentType<{ size?: number; strokeWidth?: number; "aria-hidden"?: boolean }>;
  /** Pages listed under the area while it is open. */
  pages?: ShellPage[];
  /** Shown beside the label, e.g. a count of open alerts. */
  badge?: ReactNode;
}

export interface Crumb {
  label: string;
  /** Omit for the current page. */
  to?: string;
}

export interface AppShellProps {
  /** Where the logo goes. An absolute URL leaves the app (e.g. the marketing site). */
  homeHref: string;
  crumbs?: Crumb[];
  /** The right side of the header: who is signed in and the way out. */
  account?: ReactNode;
  /** Omit to show the frame without a side list (e.g. before a workspace exists). */
  side?: {
    /** The project box at the top of the side list. */
    project: ReactNode;
    /** The accessible name of the side navigation. */
    label: string;
    areas: ShellArea[];
    /** The open area's key. */
    current: string;
    /** Hide the area list (e.g. a closed organization). */
    hideAreas?: boolean;
    /** Mark the open area's row as well as its link (the client workspace does). */
    markOpenRow?: boolean;
  };
  /** Extra classes on `<main>`, e.g. `ws-main` or `az-staff`. */
  mainClassName?: string;
  children: ReactNode;
}

function AreaIcon({ area }: { area: ShellArea }) {
  const Icon = area.icon;
  return (
    <span className="az-hub-icon" data-area={area.key}>
      <Icon size={24} strokeWidth={2} aria-hidden />
    </span>
  );
}

function HomeLink({ href }: { href: string }) {
  // Both are rendered; kit.css shows the one that reads on the current theme.
  const logo = (
    <>
      <img className="az-logo-light" src={logoOnLight} alt="" width="199" height="46" />
      <img className="az-logo-dark" src={logoOnDark} alt="" width="199" height="46" />
    </>
  );
  if (/^https?:\/\//.test(href)) {
    return (
      <a href={href} className="az-brand" aria-label="Connect Answer home">
        {logo}
      </a>
    );
  }
  return (
    <Link to={href} className="az-brand" aria-label="Connect Answer home">
      {logo}
    </Link>
  );
}

export function Breadcrumbs({ crumbs }: { crumbs: Crumb[] }) {
  return (
    <nav className="az-crumbs" aria-label="Breadcrumb">
      <ol>
        {crumbs.map((crumb, index) => (
          <li key={`${index}-${crumb.label}`}>
            {crumb.to ? (
              <Link to={crumb.to}>{crumb.label}</Link>
            ) : (
              <span aria-current="page">{crumb.label}</span>
            )}
          </li>
        ))}
      </ol>
    </nav>
  );
}

export function AppShell({ homeHref, crumbs, account, side, mainClassName, children }: AppShellProps) {
  const [collapsed, setCollapsed] = useState(false);

  return (
    <div className="az ad-shell">
      <a className="skip" href="#content">
        Skip to content
      </a>
      <header className="az-top">
        <HomeLink href={homeHref} />
        {crumbs && crumbs.length > 0 ? <Breadcrumbs crumbs={crumbs} /> : <span />}
        {account}
      </header>
      <div className="az-body">
        {side ? (
          <aside className="az-side" data-collapsed={collapsed ? "true" : undefined}>
            <div className="az-project">{side.project}</div>
            {side.hideAreas ? null : (
              <nav aria-label={side.label}>
                <ul className="az-hubs">
                  {side.areas.map((area) => {
                    const open = area.key === side.current;
                    const pages = area.pages ?? [];
                    return (
                      <li key={area.key} data-open={open && side.markOpenRow ? "true" : undefined}>
                        <Link
                          to={area.to}
                          className="az-hub"
                          aria-current={open && pages.length === 0 ? "page" : undefined}
                          title={collapsed ? area.label : undefined}
                        >
                          <AreaIcon area={area} />
                          <span>{area.label}</span>
                          {area.badge}
                        </Link>
                        {open && pages.length > 0 && !collapsed ? (
                          <ul className="az-pages">
                            {pages.map((page) => (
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
              onClick={() => setCollapsed((value) => !value)}
              aria-label={collapsed ? "Expand the menu" : "Collapse the menu"}
              aria-expanded={!collapsed}
            >
              {collapsed ? <ChevronsRight aria-hidden /> : <ChevronsLeft aria-hidden />}
            </button>
          </aside>
        ) : null}
        <main id="content" className={["ad-main", "az-main", mainClassName].filter(Boolean).join(" ")}>
          {children}
        </main>
      </div>
    </div>
  );
}
