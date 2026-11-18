import { useId, useState, type ReactNode } from "react";

export interface Column<T> {
  key: string;
  header: string;
  render: (row: T) => ReactNode;
  /** Set to let people sort by this column. It is the name the server sorts by. */
  sortKey?: string;
  align?: "start" | "end";
}

export interface SortState {
  key: string;
  direction: "asc" | "desc";
}

export interface PageState {
  /** Zero-based page number. */
  page: number;
  pageSize: number;
}

export const PAGE_SIZES = [10, 25, 50, 100];

interface DataTableProps<T> {
  /** Read to screen readers as the table's name. */
  caption: string;
  columns: Column<T>[];
  /** null while the first page is loading. */
  rows: T[] | null;
  rowKey: (row: T) => string;
  total: number;
  paging: PageState;
  onPaging: (next: PageState) => void;
  sort?: SortState;
  onSort?: (next: SortState) => void;
  error?: string;
  empty: string;
}

function pageNumbers(current: number, last: number): (number | "gap")[] {
  const wanted = new Set([0, last, current - 1, current, current + 1]);
  const pages = [...wanted].filter((page) => page >= 0 && page <= last).sort((a, b) => a - b);
  const out: (number | "gap")[] = [];
  pages.forEach((page, index) => {
    const previous = pages[index - 1];
    if (previous !== undefined && page - previous > 1) out.push("gap");
    out.push(page);
  });
  return out;
}

/** A table with sortable headers and a pager. The caller fetches each page. */
export function DataTable<T>({
  caption,
  columns,
  rows,
  rowKey,
  total,
  paging,
  onPaging,
  sort,
  onSort,
  error,
  empty,
}: DataTableProps<T>) {
  const sizeId = useId();
  const last = Math.max(0, Math.ceil(total / paging.pageSize) - 1);
  const first = total === 0 ? 0 : paging.page * paging.pageSize + 1;
  const end = Math.min(total, (paging.page + 1) * paging.pageSize);

  const toggle = (key: string) => {
    if (!onSort) return;
    const ascending = sort?.key === key && sort.direction === "asc";
    onSort({ key, direction: ascending ? "desc" : "asc" });
  };

  return (
    <div className="dt">
      <div className="dt-scroll">
        <table>
          <caption className="visually-hidden">{caption}</caption>
          <thead>
            <tr>
              {columns.map((column) => {
                const active = column.sortKey !== undefined && sort?.key === column.sortKey;
                const direction = active ? sort?.direction : undefined;
                return (
                  <th
                    key={column.key}
                    scope="col"
                    data-align={column.align}
                    aria-sort={
                      direction === "asc"
                        ? "ascending"
                        : direction === "desc"
                          ? "descending"
                          : undefined
                    }
                  >
                    {column.sortKey && onSort ? (
                      <button
                        type="button"
                        className="dt-sort"
                        onClick={() => toggle(column.sortKey as string)}
                      >
                        {column.header}
                        <span aria-hidden="true">
                          {direction === "asc" ? "↑" : direction === "desc" ? "↓" : "↕"}
                        </span>
                      </button>
                    ) : (
                      column.header
                    )}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {error ? (
              <tr>
                <td colSpan={columns.length} className="dt-note" role="alert">
                  {error}
                </td>
              </tr>
            ) : rows === null ? (
              <tr>
                <td colSpan={columns.length} className="dt-note" role="status">
                  Loading...
                </td>
              </tr>
            ) : rows.length === 0 ? (
              <tr>
                <td colSpan={columns.length} className="dt-note">
                  {empty}
                </td>
              </tr>
            ) : (
              rows.map((row) => (
                <tr key={rowKey(row)}>
                  {columns.map((column) => (
                    <td key={column.key} data-align={column.align} data-label={column.header}>
                      {column.render(row)}
                    </td>
                  ))}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
      <div className="dt-foot">
        <p role="status">
          {total === 0 ? "No rows" : `Showing ${first} to ${end} of ${total}`}
        </p>
        <div className="dt-pager">
          <label htmlFor={sizeId}>Rows per page</label>
          <select
            id={sizeId}
            value={paging.pageSize}
            onChange={(event) => onPaging({ page: 0, pageSize: Number(event.target.value) })}
          >
            {PAGE_SIZES.map((size) => (
              <option key={size} value={size}>
                {size}
              </option>
            ))}
          </select>
          <nav aria-label={`${caption} pages`}>
            <button
              type="button"
              disabled={paging.page === 0}
              onClick={() => onPaging({ ...paging, page: paging.page - 1 })}
            >
              Previous
            </button>
            {pageNumbers(paging.page, last).map((page, index) =>
              page === "gap" ? (
                <span key={`gap-${index}`} aria-hidden="true">
                  …
                </span>
              ) : (
                <button
                  key={page}
                  type="button"
                  aria-current={page === paging.page ? "page" : undefined}
                  aria-label={`Page ${page + 1}`}
                  onClick={() => onPaging({ ...paging, page })}
                >
                  {page + 1}
                </button>
              ),
            )}
            <button
              type="button"
              disabled={paging.page >= last}
              onClick={() => onPaging({ ...paging, page: paging.page + 1 })}
            >
              Next
            </button>
          </nav>
        </div>
      </div>
    </div>
  );
}

/** Pages a list that is already in memory, for short lists that arrive whole. */
export function useLocalPaging<T>(rows: T[] | null, initialSize = 10) {
  const [paging, setPaging] = useState<PageState>({ page: 0, pageSize: initialSize });
  const total = rows?.length ?? 0;
  const lastPage = Math.max(0, Math.ceil(total / paging.pageSize) - 1);
  const page = Math.min(paging.page, lastPage);
  const visible = rows ? rows.slice(page * paging.pageSize, (page + 1) * paging.pageSize) : null;
  return { visible, total, paging: { ...paging, page }, setPaging };
}
