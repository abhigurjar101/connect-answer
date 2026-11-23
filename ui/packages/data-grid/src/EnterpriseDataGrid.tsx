import {
  flexRender,
  getCoreRowModel,
  useReactTable,
  type ColumnDef,
  type SortingState,
} from "@tanstack/react-table";
import { useVirtualizer } from "@tanstack/react-virtual";
import { useId, useRef, useState, type ReactNode } from "react";

/**
 * `EnterpriseDataGrid` (blueprint decision 005, chapter 12 §3): TanStack Table and
 * TanStack Virtual behind one adapter. Features import this package, never TanStack.
 *
 * G1 behaviour: the server pages and sorts; the grid shows loading, empty and error
 * states, a pager with page sizes, and sortable headers. Long pages are virtualised.
 * The markup and classes (`.dt`) are the staff portal's table, so the look is unchanged.
 */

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

/** Rows beyond this many on one page are virtualised. */
const VIRTUALIZE_FROM = 200;
const ROW_ESTIMATE = 41;

export interface EnterpriseDataGridProps<T> {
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

interface ColumnMeta {
  align?: "start" | "end";
  sortKey?: string;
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

/** A server-driven table with sortable headers and a pager. The caller fetches each page. */
export function EnterpriseDataGrid<T>({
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
}: EnterpriseDataGridProps<T>) {
  const sizeId = useId();
  const scrollRef = useRef<HTMLDivElement>(null);
  const last = Math.max(0, Math.ceil(total / paging.pageSize) - 1);
  const first = total === 0 ? 0 : paging.page * paging.pageSize + 1;
  const end = Math.min(total, (paging.page + 1) * paging.pageSize);

  const columnDefs: ColumnDef<T>[] = columns.map((column) => ({
    id: column.key,
    header: column.header,
    cell: (context) => column.render(context.row.original),
    enableSorting: column.sortKey !== undefined,
    meta: { align: column.align, sortKey: column.sortKey } satisfies ColumnMeta,
  }));

  const sorting: SortingState = sort
    ? columns
        .filter((column) => column.sortKey === sort.key)
        .map((column) => ({ id: column.key, desc: sort.direction === "desc" }))
    : [];

  // The server owns paging and sorting: the table only renders what it is given.
  const table = useReactTable({
    data: rows ?? [],
    columns: columnDefs,
    getCoreRowModel: getCoreRowModel(),
    getRowId: (row) => rowKey(row),
    manualPagination: true,
    manualSorting: true,
    rowCount: total,
    state: { sorting, pagination: { pageIndex: paging.page, pageSize: paging.pageSize } },
  });

  const bodyRows = table.getRowModel().rows;
  const virtual = bodyRows.length > VIRTUALIZE_FROM;
  const virtualizer = useVirtualizer({
    count: virtual ? bodyRows.length : 0,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_ESTIMATE,
    overscan: 10,
  });
  const items = virtual ? virtualizer.getVirtualItems() : [];
  const padTop = virtual && items.length ? (items[0]?.start ?? 0) : 0;
  const padBottom =
    virtual && items.length ? virtualizer.getTotalSize() - (items[items.length - 1]?.end ?? 0) : 0;
  const visible = virtual ? items.map((item) => bodyRows[item.index]!) : bodyRows;

  const toggle = (key: string) => {
    if (!onSort) return;
    const ascending = sort?.key === key && sort.direction === "asc";
    onSort({ key, direction: ascending ? "desc" : "asc" });
  };

  return (
    <div className="dt">
      <div
        className="dt-scroll"
        ref={scrollRef}
        style={virtual ? { maxHeight: "70vh", overflowY: "auto" } : undefined}
      >
        <table>
          <caption className="visually-hidden">{caption}</caption>
          <thead>
            {table.getHeaderGroups().map((group) => (
              <tr key={group.id}>
                {group.headers.map((header) => {
                  const meta = header.column.columnDef.meta as ColumnMeta | undefined;
                  const sortKey = meta?.sortKey;
                  const active = sortKey !== undefined && sort?.key === sortKey;
                  const direction = active ? sort?.direction : undefined;
                  const label = header.column.columnDef.header as string;
                  return (
                    <th
                      key={header.id}
                      scope="col"
                      data-align={meta?.align}
                      aria-sort={
                        direction === "asc"
                          ? "ascending"
                          : direction === "desc"
                            ? "descending"
                            : undefined
                      }
                    >
                      {sortKey && onSort ? (
                        <button type="button" className="dt-sort" onClick={() => toggle(sortKey)}>
                          {label}
                          <span aria-hidden="true">
                            {direction === "asc" ? "↑" : direction === "desc" ? "↓" : "↕"}
                          </span>
                        </button>
                      ) : (
                        label
                      )}
                    </th>
                  );
                })}
              </tr>
            ))}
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
              <>
                {padTop > 0 ? (
                  <tr aria-hidden="true">
                    <td colSpan={columns.length} style={{ height: padTop, padding: 0 }} />
                  </tr>
                ) : null}
                {visible.map((row) => (
                  <tr key={row.id}>
                    {row.getVisibleCells().map((cell) => {
                      const meta = cell.column.columnDef.meta as ColumnMeta | undefined;
                      return (
                        <td
                          key={cell.id}
                          data-align={meta?.align}
                          data-label={cell.column.columnDef.header as string}
                        >
                          {flexRender(cell.column.columnDef.cell, cell.getContext())}
                        </td>
                      );
                    })}
                  </tr>
                ))}
                {padBottom > 0 ? (
                  <tr aria-hidden="true">
                    <td colSpan={columns.length} style={{ height: padBottom, padding: 0 }} />
                  </tr>
                ) : null}
              </>
            )}
          </tbody>
        </table>
      </div>
      <div className="dt-foot">
        <p role="status">{total === 0 ? "No rows" : `Showing ${first} to ${end} of ${total}`}</p>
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
