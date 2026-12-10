import { logoOnLight } from "@connect/ui-web";
import { ChevronRight, Menu } from "lucide-react";
import { useState } from "react";
import { Link, useLocation } from "react-router";

import { activeItem, CLASSIC_HOME, type NavNode } from "../registry/registry";

/**
 * The classic left menu: the old navigation's items and collapsable groups, in its order,
 * an icon and a label each, the open page's item filled blue. The top button folds the
 * menu down to its icons, as the old one did.
 */
export function SideNav({
  tree,
  folded,
  onFold,
}: {
  tree: NavNode[];
  folded: boolean;
  onFold: () => void;
}) {
  const { pathname } = useLocation();
  const active = activeItem(tree, pathname);
  const openGroup = tree.find((node) => node.children.some((child) => child.id === active?.id))?.id;
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const isOpen = (id: string) => open[id] ?? id === openGroup;

  return (
    <aside className="cc-side">
      <div className="cc-side-top">
        <button
          type="button"
          className="cc-side-toggle"
          onClick={onFold}
          aria-label={folded ? "Open the menu" : "Fold the menu"}
          aria-expanded={!folded}
        >
          <Menu size={20} aria-hidden />
        </button>
        <Link to={CLASSIC_HOME} aria-label="Dashboard">
          <img className="cc-side-logo" src={logoOnLight} alt="" />
        </Link>
      </div>
      <nav className="cc-nav" aria-label="Main menu">
        <ul>
          {tree.map((node) => {
            const Icon = node.icon;
            if (node.group) {
              const expanded = isOpen(node.id);
              return (
                <li key={node.id} className={expanded ? "cc-nav-open" : undefined}>
                  <button
                    type="button"
                    className="cc-nav-link"
                    aria-expanded={expanded}
                    title={node.title}
                    onClick={() => setOpen((state) => ({ ...state, [node.id]: !expanded }))}
                  >
                    {Icon ? <Icon size={18} aria-hidden /> : null}
                    <span className="cc-nav-title">{node.title}</span>
                    <ChevronRight className="cc-nav-arrow" size={14} aria-hidden />
                  </button>
                  {expanded ? (
                    <ul className="cc-nav-children">
                      {node.children.map((child) => (
                        <NavItem key={child.id} node={child} active={active?.id === child.id} />
                      ))}
                    </ul>
                  ) : null}
                </li>
              );
            }
            return <NavItem key={node.id} node={node} active={active?.id === node.id} />;
          })}
        </ul>
      </nav>
    </aside>
  );
}

function NavItem({ node, active }: { node: NavNode; active: boolean }) {
  const Icon = node.icon;
  return (
    <li>
      <Link
        to={node.to!}
        className={active ? "cc-nav-link cc-active" : "cc-nav-link"}
        aria-current={active ? "page" : undefined}
        title={node.title}
      >
        {Icon ? <Icon size={18} aria-hidden /> : null}
        <span className="cc-nav-title">{node.title}</span>
      </Link>
    </li>
  );
}
