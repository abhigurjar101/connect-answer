import { ChevronRight } from "lucide-react";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router";

/**
 * The classic page header: a blue title bar (title, then the page's buttons on the right)
 * and a breadcrumb under it. The shell draws it from the registered page's `title` and
 * `crumbs`; a page changes it while shown with `useClassicHeader`.
 */

export interface Crumb {
  label: string;
  to?: string;
}

export interface HeaderOverride {
  title?: string;
  /** Buttons on the right of the title bar (use `.cc-btn`). */
  actions?: ReactNode;
  crumbs?: Crumb[];
}

type Setter = (value: HeaderOverride | null) => void;

const HeaderContext = createContext<Setter | null>(null);

export function HeaderOverrideProvider({
  children,
  onChange,
}: {
  children: ReactNode;
  onChange: Setter;
}) {
  return <HeaderContext.Provider value={onChange}>{children}</HeaderContext.Provider>;
}

/** Lets a page set its title, buttons or breadcrumb while it is shown. Pass a stable or
 *  memoised value; it is applied on each change and cleared when the page leaves. */
export function useClassicHeader(value: HeaderOverride) {
  const set = useContext(HeaderContext);
  useEffect(() => {
    set?.(value);
  }, [set, value]);
  useEffect(() => () => set?.(null), [set]);
}

/** State for the shell: the current override. */
export function useHeaderOverride() {
  return useState<HeaderOverride | null>(null);
}

export function TitleBar({ title, actions }: { title: string; actions?: ReactNode }) {
  return (
    <div className="cc-title-panel">
      <h1>{title}</h1>
      <span className="cc-title-space" />
      {actions ? <div className="cc-title-actions">{actions}</div> : null}
    </div>
  );
}

export function Breadcrumb({ crumbs }: { crumbs: Crumb[] }) {
  if (!crumbs.length) return null;
  return (
    <nav className="cc-breadcrumb" aria-label="Breadcrumb">
      <ol>
        {crumbs.map((crumb, index) => {
          const last = index === crumbs.length - 1;
          return (
            <li key={`${crumb.label}-${index}`}>
              {crumb.to && !last ? (
                <Link to={crumb.to}>{crumb.label}</Link>
              ) : (
                <span aria-current={last ? "page" : undefined}>{crumb.label}</span>
              )}
              {last ? null : <ChevronRight size={14} aria-hidden />}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
