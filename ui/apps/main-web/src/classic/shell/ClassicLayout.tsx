import { createContext, useContext, useEffect, useMemo, useState } from "react";
import { Outlet, useMatches } from "react-router";

import { UiSwitch } from "../../app/uiMode/UiSwitch";
import { useUiModeEntry } from "../../app/uiMode/useUiMode";
import { WorkspaceProvider, useWorkspace } from "../../app/WorkspaceContext";
import { ConfirmProvider } from "../components/Dialog";
import { ClassicToastProvider } from "../components/Toasts";
import { classicModules } from "../registry";
import { CLASSIC_HOME, navTree, type NavNode } from "../registry/registry";
import type { ClassicHandle } from "../routes";
import "../theme/classic.css";
import { useClassicAccess } from "./access";
import { Header } from "./Header";
import { Breadcrumb, HeaderOverrideProvider, TitleBar, useHeaderOverride, type Crumb } from "./PageHeader";
import { SideNav } from "./SideNav";

/**
 * The classic shell: the earlier product's frame, rebuilt. Left menu, top bar, a blue
 * title bar with a breadcrumb over each page, and the footer. Pages come from the module
 * registry (`src/classic/modules/*`). Everything, toasts and dialogs included, renders
 * inside the `.ca-classic` root so the classic styles reach it.
 */

const FOLDED = "connect.classic.folded";

function readFolded(): boolean {
  try {
    return window.localStorage.getItem(FOLDED) === "1";
  } catch {
    return false;
  }
}

const FoldContext = createContext<{ folded: boolean; fold: () => void }>({ folded: false, fold: () => {} });

function Footer() {
  return (
    <footer className="cc-footer">
      <p>© {new Date().getFullYear()} ConnectAnswer.com</p>
    </footer>
  );
}

/** The trail before a page's title: the menu group or item the page sits under. */
export function trail(tree: NavNode[], path: string): Crumb[] {
  for (const node of tree) {
    for (const child of node.children) {
      if (child.to && (path === child.to || path.startsWith(`${child.to}/`))) {
        return [{ label: node.title }, ...(path === child.to ? [] : [{ label: child.title, to: child.to }])];
      }
    }
    if (node.to && path !== node.to && path.startsWith(`${node.to}/`)) return [{ label: node.title, to: node.to }];
  }
  return [];
}

function Inside() {
  useUiModeEntry("classic");
  const { folded, fold } = useContext(FoldContext);
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const tree = useMemo(
    () => navTree(classicModules, { can: access.can, canManage: access.canManage }),
    [access],
  );
  const matches = useMatches();
  const page = [...matches]
    .reverse()
    .map((match) => (match.handle as ClassicHandle | undefined)?.classicPage)
    .find(Boolean);
  const [override, setOverride] = useHeaderOverride();
  const closed = tenant.lifecycle_status === "suspended" || tenant.lifecycle_status === "archived";

  const title = override?.title ?? page?.title ?? "";
  const home = page?.path === CLASSIC_HOME;
  const crumbs: Crumb[] =
    override?.crumbs ??
    (home
      ? [{ label: "Dashboard" }, { label: "User" }]
      : [
          { label: "Dashboard", to: CLASSIC_HOME },
          ...(page?.crumbs ?? (page ? trail(tree, page.path) : [])),
          { label: title },
        ]
    ).filter((crumb, index, list) => index === 0 || crumb.label !== list[index - 1]!.label);

  useEffect(() => {
    document.title = title ? `${title} | Connect Answer` : "Connect Answer";
  }, [title]);

  return (
    <>
      <SideNav tree={closed ? [] : tree} folded={folded} onFold={fold} />
      <div className="cc-body">
        <Header />
        <main className="cc-main" id="content">
          <div className="cc-content">
            {closed ? (
              <>
                <TitleBar title={tenant.name} />
                <div className="cc-page">
                  <p className="cc-alert" data-tone="error" role="status">
                    This organization is {tenant.lifecycle_status === "suspended" ? "suspended" : "closed"}.
                    Contact us at sales@connectanswer.com to talk about restoring access.
                  </p>
                </div>
              </>
            ) : (
              <HeaderOverrideProvider onChange={setOverride}>
                {page && !page.bare ? (
                  <>
                    <TitleBar title={title} actions={override?.actions} />
                    <Breadcrumb crumbs={crumbs} />
                  </>
                ) : null}
                <div className="cc-page">
                  <Outlet />
                </div>
              </HeaderOverrideProvider>
            )}
          </div>
          <Footer />
        </main>
      </div>
    </>
  );
}

function NoOrganization() {
  return (
    <div className="cc-body">
      <header className="cc-header">
        <span className="cc-tenant">Connect Answer</span>
        <div className="cc-header-right">
          <UiSwitch shell="classic" />
        </div>
      </header>
      <main className="cc-main" id="content">
        <div className="cc-content">
          <TitleBar title="No organization yet" />
          <div className="cc-page">
            <p>
              Your account isn&apos;t linked to an organization. If you were invited, open the link in your
              invitation email.
            </p>
          </div>
        </div>
        <Footer />
      </main>
    </div>
  );
}

/** The classic shell. It is only rendered inside `RequireSession`. */
export function ClassicLayout() {
  const [folded, setFolded] = useState(readFolded);
  const fold = useMemo(
    () => () =>
      setFolded((value) => {
        try {
          window.localStorage.setItem(FOLDED, value ? "0" : "1");
        } catch {
          // The menu still folds for this visit.
        }
        return !value;
      }),
    [],
  );
  return (
    <div className={folded ? "ca-classic cc-folded" : "ca-classic"}>
      <FoldContext.Provider value={{ folded, fold }}>
        <ClassicToastProvider>
          <ConfirmProvider>
            <WorkspaceProvider fallback={<NoOrganization />}>
              <Inside />
            </WorkspaceProvider>
          </ConfirmProvider>
        </ClassicToastProvider>
      </FoldContext.Provider>
    </div>
  );
}
