import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, Settings } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";

/**
 * The classic data grid, after the old product's grid: a floating filter under each
 * header, sorting by clicking a header, "Items per page" and page arrows at the foot, and
 * a settings menu (gear) with the column chooser, "Clear All Filters", "Export Visible" and,
 * with a `storageKey`, "Save Grid Settings".
 *
 * Two ways to feed it:
 * - client: pass every row in `rows`; the grid filters, sorts and pages them itself;
 * - server: pass the page in `rows`, the count in `total`, and `onQueryChange`; the grid
 *   tells you the offset, limit, sort and filters to ask the API for (`useGridQuery`).
 */

export interface GridColumn<T> {
  id: string;
  header: string;
  /** Plain value, used for sorting, filtering and export. Defaults to `row[id]`. */
  value?: (row: T) => string | number | boolean | null | undefined;
  /** What the cell shows; defaults to the value. */
  cell?: (row: T) => ReactNode;
  /** Default true. */
  sortable?: boolean;
  /** "text" (default), a list of choices, or false for no filter. */
  filter?: "text" | { options: { value: string; label: string }[] } | false;
  /** Hidden until chosen in the column chooser. */
  hidden?: boolean;
  width?: number | string;
  align?: "left" | "right" | "center";
}

export type SortDir = "asc" | "desc";

export interface GridQuery {
  offset: number;
  limit: number;
  sort: { id: string; dir: SortDir } | null;
  filters: Record<string, string>;
}

export const PAGE_SIZES = [10, 25, 50, 100];
export const DEFAULT_PAGE_SIZE = 50;

export interface DataGridProps<T> {
  columns: GridColumn<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  /** Server mode: the number of rows the API has for the query. */
  total?: number;
  /** Server mode: called with the query whenever paging, sorting or a filter changes. */
  onQueryChange?: (query: GridQuery) => void;
  /** Server mode: the query the rows answer (from `useGridQuery`). */
  query?: GridQuery;
  loading?: boolean;
  /** Shown instead of the rows (for example a "no access" message). */
  error?: ReactNode;
  onRowClick?: (row: T) => void;
  emptyText?: string;
  pageSizes?: number[];
  defaultPageSize?: number;
  /** Buttons or text on the left of the tool row. */
  toolbar?: ReactNode;
  /** Keeps column choices and page size in this browser under this key. */
  storageKey?: string;
  /** The file name for "Export Visible", without ".csv". */
  exportName?: string;
  /** Accessible name of the table. */
  label: string;
}

function rawValue<T>(column: GridColumn<T>, row: T): string | number | boolean | null | undefined {
  if (column.value) return column.value(row);
  const value = (row as Record<string, unknown>)[column.id];
  return typeof value === "string" || typeof value === "number" || typeof value === "boolean" ? value : null;
}

function text(value: string | number | boolean | null | undefined): string {
  return value === null || value === undefined ? "" : String(value);
}

function compare(a: unknown, b: unknown): number {
  if (typeof a === "number" && typeof b === "number") return a - b;
  return text(a as string).localeCompare(text(b as string), undefined, { numeric: true, sensitivity: "base" });
}

/** Rows as the client-side grid shows them: filtered, sorted, one page. */
export function applyQuery<T>(rows: T[], columns: GridColumn<T>[], query: GridQuery): { rows: T[]; total: number } {
  let found = rows;
  for (const [id, wanted] of Object.entries(query.filters)) {
    if (!wanted) continue;
    const column = columns.find((item) => item.id === id);
    if (!column) continue;
    const exact = typeof column.filter === "object";
    const needle = wanted.toLowerCase();
    found = found.filter((row) => {
      const value = text(rawValue(column, row)).toLowerCase();
      return exact ? value === needle : value.includes(needle);
    });
  }
  if (query.sort) {
    const column = columns.find((item) => item.id === query.sort!.id);
    if (column) {
      const sign = query.sort.dir === "asc" ? 1 : -1;
      found = [...found].sort((a, b) => sign * compare(rawValue(column, a), rawValue(column, b)));
    }
  }
  return { rows: found.slice(query.offset, query.offset + query.limit), total: found.length };
}

interface Saved {
  hidden: string[];
  limit: number;
}

function readSaved(key?: string): Saved | null {
  if (!key) return null;
  try {
    const raw = window.localStorage.getItem(`connect.classic-grid.${key}`);
    return raw ? (JSON.parse(raw) as Saved) : null;
  } catch {
    return null;
  }
}

function writeSaved(key: string, saved: Saved) {
  try {
    window.localStorage.setItem(`connect.classic-grid.${key}`, JSON.stringify(saved));
  } catch {
    // Storage unavailable: the choice lasts until the page closes.
  }
}

/** Holds a server-side grid's query. Pass `query` and `onQueryChange` to the grid and use
 *  `query` to call the API. */
export function useGridQuery(defaultLimit = DEFAULT_PAGE_SIZE) {
  const [query, setQuery] = useState<GridQuery>({ offset: 0, limit: defaultLimit, sort: null, filters: {} });
  return { query, onQueryChange: setQuery };
}

function toCsv<T>(rows: T[], columns: GridColumn<T>[]): string {
  const quote = (value: string) => (/[",\n]/.test(value) ? `"${value.replace(/"/g, '""')}"` : value);
  const lines = [columns.map((column) => quote(column.header)).join(",")];
  for (const row of rows) lines.push(columns.map((column) => quote(text(rawValue(column, row)))).join(","));
  return lines.join("\n");
}

export function DataGrid<T>({
  columns,
  rows,
  rowKey,
  total,
  onQueryChange,
  query: given,
  loading,
  error,
  onRowClick,
  emptyText = "No Rows To Show",
  pageSizes = PAGE_SIZES,
  defaultPageSize = DEFAULT_PAGE_SIZE,
  toolbar,
  storageKey,
  exportName,
  label,
}: DataGridProps<T>) {
  const server = Boolean(onQueryChange);
  const saved = useMemo(() => readSaved(storageKey), [storageKey]);
  const [hidden, setHidden] = useState<Set<string>>(
    () => new Set(saved?.hidden ?? columns.filter((column) => column.hidden).map((column) => column.id)),
  );
  const [local, setLocal] = useState<GridQuery>(() => ({
    offset: 0,
    limit: saved?.limit ?? given?.limit ?? defaultPageSize,
    sort: null,
    filters: {},
  }));
  const query = server && given ? given : local;
  const [menu, setMenu] = useState(false);
  const menuBox = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!menu) return;
    const close = (event: MouseEvent) => {
      if (menuBox.current && !menuBox.current.contains(event.target as Node)) setMenu(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [menu]);

  const change = (next: GridQuery) => {
    if (server) onQueryChange!(next);
    else setLocal(next);
  };

  const shown = columns.filter((column) => !hidden.has(column.id));
  const page = server ? { rows, total: total ?? rows.length } : applyQuery(rows, columns, query);
  const count = page.total;
  const first = count ? query.offset + 1 : 0;
  const last = Math.min(query.offset + query.limit, count);
  const pages = Math.max(1, Math.ceil(count / query.limit));
  const current = Math.floor(query.offset / query.limit) + 1;

  const sortBy = (column: GridColumn<T>) => {
    if (column.sortable === false) return;
    const sort =
      query.sort?.id !== column.id
        ? { id: column.id, dir: "asc" as const }
        : query.sort.dir === "asc"
          ? { id: column.id, dir: "desc" as const }
          : null;
    change({ ...query, sort, offset: 0 });
  };

  const filterBy = (id: string, value: string) => {
    change({ ...query, filters: { ...query.filters, [id]: value }, offset: 0 });
  };

  const goTo = (pageNumber: number) => {
    const bounded = Math.min(Math.max(pageNumber, 1), pages);
    change({ ...query, offset: (bounded - 1) * query.limit });
  };

  const exportVisible = () => {
    const blob = new Blob([toCsv(page.rows, shown)], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${exportName ?? label}.csv`;
    link.click();
    URL.revokeObjectURL(url);
    setMenu(false);
  };

  const hasFilters = shown.some((column) => column.filter !== false);

  return (
    <div className="cc-grid">
      <div className="cc-grid-tools">
        <div>{toolbar}</div>
        <div className="cc-columns" ref={menuBox}>
          <button
            type="button"
            className="cc-icon-button"
            aria-label="Grid Settings"
            title="Grid Settings"
            aria-expanded={menu}
            onClick={() => setMenu((value) => !value)}
          >
            <Settings size={16} aria-hidden />
          </button>
          {menu ? (
            <div className="cc-menu" role="dialog" aria-label="Grid Settings">
              {storageKey ? (
                <button
                  type="button"
                  className="cc-menu-item"
                  onClick={() => {
                    writeSaved(storageKey, { hidden: [...hidden], limit: query.limit });
                    setMenu(false);
                  }}
                >
                  Save Grid Settings
                </button>
              ) : null}
              <button
                type="button"
                className="cc-menu-item"
                onClick={() => {
                  change({ ...query, filters: {}, offset: 0 });
                  setMenu(false);
                }}
              >
                Clear All Filters
              </button>
              <button type="button" className="cc-menu-item" onClick={exportVisible}>
                Export Visible
              </button>
              <fieldset style={{ border: 0, margin: 0, padding: "4px 16px" }}>
                <legend className="cc-field-label">Columns</legend>
                {columns.map((column) => (
                  <label key={column.id} className="cc-check">
                    <input
                      type="checkbox"
                      checked={!hidden.has(column.id)}
                      disabled={!hidden.has(column.id) && shown.length === 1}
                      onChange={() =>
                        setHidden((set) => {
                          const next = new Set(set);
                          if (next.has(column.id)) next.delete(column.id);
                          else next.add(column.id);
                          return next;
                        })
                      }
                    />
                    <span>{column.header}</span>
                  </label>
                ))}
              </fieldset>
            </div>
          ) : null}
        </div>
      </div>
      <div className="cc-grid-scroll">
        <table aria-label={label} aria-busy={loading || undefined}>
          <thead>
            <tr>
              {shown.map((column) => {
                const sorted = query.sort?.id === column.id ? query.sort.dir : null;
                return (
                  <th
                    key={column.id}
                    scope="col"
                    style={{ width: column.width, textAlign: column.align }}
                    aria-sort={sorted === "asc" ? "ascending" : sorted === "desc" ? "descending" : undefined}
                  >
                    {column.sortable === false ? (
                      column.header
                    ) : (
                      <button type="button" className="cc-sort" onClick={() => sortBy(column)}>
                        {column.header}
                        {sorted === "asc" ? <ArrowUp size={12} aria-hidden /> : null}
                        {sorted === "desc" ? <ArrowDown size={12} aria-hidden /> : null}
                      </button>
                    )}
                  </th>
                );
              })}
            </tr>
            {hasFilters ? (
              <tr className="cc-grid-filters">
                {shown.map((column) => (
                  <th key={column.id} scope="col">
                    {column.filter === false ? null : typeof column.filter === "object" ? (
                      <select
                        aria-label={`Filter ${column.header}`}
                        value={query.filters[column.id] ?? ""}
                        onChange={(event) => filterBy(column.id, event.target.value)}
                      >
                        <option value="">All</option>
                        {column.filter.options.map((option) => (
                          <option key={option.value} value={option.value}>
                            {option.label}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <input
                        type="text"
                        aria-label={`Filter ${column.header}`}
                        value={query.filters[column.id] ?? ""}
                        onChange={(event) => filterBy(column.id, event.target.value)}
                      />
                    )}
                  </th>
                ))}
              </tr>
            ) : null}
          </thead>
          <tbody>
            {error ? (
              <tr>
                <td colSpan={shown.length} className="cc-grid-empty">
                  {error}
                </td>
              </tr>
            ) : loading && !page.rows.length ? (
              <tr>
                <td colSpan={shown.length} className="cc-grid-empty" role="status">
                  Loading...
                </td>
              </tr>
            ) : page.rows.length ? (
              page.rows.map((row) => (
                <tr
                  key={rowKey(row)}
                  className={onRowClick ? "cc-clickable" : undefined}
                  onClick={onRowClick ? () => onRowClick(row) : undefined}
                >
                  {shown.map((column) => (
                    <td key={column.id} style={{ textAlign: column.align }}>
                      {column.cell ? column.cell(row) : text(rawValue(column, row))}
                    </td>
                  ))}
                </tr>
              ))
            ) : (
              <tr>
                <td colSpan={shown.length} className="cc-grid-empty">
                  {emptyText}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <div className="cc-grid-foot">
        <label>
          Items per page{" "}
          <select
            value={query.limit}
            onChange={(event) => change({ ...query, limit: Number(event.target.value), offset: 0 })}
          >
            {pageSizes.map((size) => (
              <option key={size} value={size}>
                {size}
              </option>
            ))}
          </select>
        </label>
        <span>
          {first} to {last} of {count}
        </span>
        <span>
          <button type="button" aria-label="First page" disabled={current <= 1} onClick={() => goTo(1)}>
            <ChevronsLeft size={16} aria-hidden />
          </button>
          <button type="button" aria-label="Previous page" disabled={current <= 1} onClick={() => goTo(current - 1)}>
            <ChevronLeft size={16} aria-hidden />
          </button>
          <span>
            Page {current} of {pages}
          </span>
          <button type="button" aria-label="Next page" disabled={current >= pages} onClick={() => goTo(current + 1)}>
            <ChevronRight size={16} aria-hidden />
          </button>
          <button type="button" aria-label="Last page" disabled={current >= pages} onClick={() => goTo(pages)}>
            <ChevronsRight size={16} aria-hidden />
          </button>
        </span>
      </div>
    </div>
  );
}
