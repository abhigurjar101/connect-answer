import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  FileText,
  Search,
} from "lucide-react";
import { useState, type ReactNode } from "react";

/**
 * The old report pages' left column: a search box, "Expand All" / "Collapse All", and the
 * reports in folding groups. The arrow at the top folds the column to icons.
 */

export interface TreeItem {
  id: string;
  label: string;
  hint?: string;
}

export interface TreeGroup {
  id: string;
  label: string;
  items: TreeItem[];
}

export function ReportTree({
  label,
  groups,
  selected,
  onSelect,
  extra,
  empty = "No report found.",
}: {
  label: string;
  groups: TreeGroup[];
  selected: string;
  onSelect: (id: string) => void;
  /** Shown under Expand/Collapse All (the BI page's "Ask a Reporting Question"). */
  extra?: ReactNode;
  empty?: string;
}) {
  const [folded, setFolded] = useState(false);
  const [search, setSearch] = useState("");
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const needle = search.trim().toLowerCase();
  const shown = groups
    .map((group) => ({
      ...group,
      items: group.items.filter(
        (item) => !needle || item.label.toLowerCase().includes(needle),
      ),
    }))
    .filter((group) => group.items.length);
  const isOpen = (group: TreeGroup) =>
    open[group.id] ??
    (Boolean(needle) || group.items.some((item) => item.id === selected));
  const allOpen = shown.length > 0 && shown.every(isOpen);

  return (
    <nav className="cr-tree" data-folded={folded} aria-label={label}>
      <button
        type="button"
        className="cr-tree-toggle"
        aria-label={folded ? "Expand" : "Collapse"}
        title={folded ? "Expand" : "Collapse"}
        onClick={() => setFolded((value) => !value)}
      >
        {folded ? (
          <ChevronRight size={18} aria-hidden />
        ) : (
          <ChevronLeft size={18} aria-hidden />
        )}
      </button>
      {folded ? (
        <>
          <button
            type="button"
            className="cr-tree-item"
            title="Search"
            aria-label="Search"
            onClick={() => setFolded(false)}
          >
            <Search size={18} aria-hidden />
          </button>
          {shown
            .flatMap((group) => group.items)
            .map((item) => (
              <button
                key={item.id}
                type="button"
                className="cr-tree-item"
                title={item.label}
                aria-label={item.label}
                aria-current={item.id === selected}
                onClick={() => onSelect(item.id)}
              >
                <FileText size={18} aria-hidden />
              </button>
            ))}
        </>
      ) : (
        <>
          <div className="cr-tree-search">
            <input
              type="search"
              aria-label="Search"
              placeholder="Search"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
          </div>
          <button
            type="button"
            className="cr-tree-control"
            onClick={() =>
              setOpen(
                Object.fromEntries(shown.map((group) => [group.id, !allOpen])),
              )
            }
          >
            {allOpen ? (
              <ChevronUp size={16} aria-hidden />
            ) : (
              <ChevronDown size={16} aria-hidden />
            )}
            <span>{allOpen ? "Collapse All" : "Expand All"}</span>
          </button>
          {extra}
          {shown.length === 0 ? <p className="cr-nodata">{empty}</p> : null}
          {shown.map((group) => {
            const expanded = isOpen(group);
            return (
              <div key={group.id}>
                <button
                  type="button"
                  className="cr-tree-group"
                  aria-expanded={expanded}
                  onClick={() =>
                    setOpen((state) => ({ ...state, [group.id]: !expanded }))
                  }
                >
                  {expanded ? (
                    <ChevronDown size={16} aria-hidden />
                  ) : (
                    <ChevronRight size={16} aria-hidden />
                  )}
                  <span>{group.label}</span>
                </button>
                {expanded
                  ? group.items.map((item) => (
                      <button
                        key={item.id}
                        type="button"
                        className="cr-tree-item"
                        title={item.hint ?? item.label}
                        aria-current={item.id === selected}
                        onClick={() => onSelect(item.id)}
                      >
                        {item.label}
                      </button>
                    ))
                  : null}
              </div>
            );
          })}
        </>
      )}
    </nav>
  );
}
