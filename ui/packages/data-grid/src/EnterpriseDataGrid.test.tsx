import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { EnterpriseDataGrid, useLocalPaging, type Column } from "./index";

interface Row {
  id: string;
  name: string;
  count: number;
}

const columns: Column<Row>[] = [
  { key: "name", header: "Name", render: (row) => row.name, sortKey: "name" },
  { key: "count", header: "Count", render: (row) => <strong>{row.count}</strong>, align: "end" },
];

const rows: Row[] = [
  { id: "a", name: "Acme", count: 37 },
  { id: "b", name: "Birch", count: 59 },
];

describe("EnterpriseDataGrid", () => {
  it("renders rows, the summary and the pager", () => {
    render(
      <EnterpriseDataGrid
        caption="Organizations"
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        total={42}
        paging={{ page: 1, pageSize: 10 }}
        onPaging={vi.fn()}
        empty="None"
      />,
    );
    expect(screen.getByText("Birch")).toBeTruthy();
    expect(screen.getByText("Showing 11 to 20 of 42")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Page 2" }).getAttribute("aria-current")).toBe("page");
    const cell = screen.getByText("59").closest("td");
    expect(cell?.getAttribute("data-align")).toBe("end");
    expect(cell?.getAttribute("data-label")).toBe("Count");
  });

  it("asks the server for the next sort and page", () => {
    const onSort = vi.fn();
    const onPaging = vi.fn();
    render(
      <EnterpriseDataGrid
        caption="Organizations"
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        total={42}
        paging={{ page: 0, pageSize: 10 }}
        onPaging={onPaging}
        sort={{ key: "name", direction: "asc" }}
        onSort={onSort}
        empty="None"
      />,
    );
    const header = screen.getByRole("columnheader", { name: /Name/ });
    expect(header.getAttribute("aria-sort")).toBe("ascending");
    fireEvent.click(screen.getByRole("button", { name: /Name/ }));
    expect(onSort).toHaveBeenCalledWith({ key: "name", direction: "desc" });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(onPaging).toHaveBeenCalledWith({ page: 1, pageSize: 10 });
    fireEvent.change(screen.getByLabelText("Rows per page"), { target: { value: "50" } });
    expect(onPaging).toHaveBeenCalledWith({ page: 0, pageSize: 50 });
  });

  it("shows loading, empty and error states", () => {
    const props = {
      caption: "Audit",
      columns,
      rowKey: (row: Row) => row.id,
      total: 0,
      paging: { page: 0, pageSize: 10 },
      onPaging: vi.fn(),
      empty: "No entries yet.",
    };
    const { rerender } = render(<EnterpriseDataGrid {...props} rows={null} />);
    expect(screen.getByText("Loading...")).toBeTruthy();
    rerender(<EnterpriseDataGrid {...props} rows={[]} />);
    expect(screen.getByText("No entries yet.")).toBeTruthy();
    rerender(<EnterpriseDataGrid {...props} rows={[]} error="Could not load." />);
    expect(screen.getByRole("alert").textContent).toBe("Could not load.");
  });
});

describe("useLocalPaging", () => {
  it("pages an in-memory list and clamps the page", () => {
    const list = Array.from({ length: 23 }, (_, index) => index);
    const { result } = renderHook(() => useLocalPaging(list, 10));
    expect(result.current.visible).toHaveLength(10);
    act(() => result.current.setPaging({ page: 5, pageSize: 10 }));
    expect(result.current.paging.page).toBe(2);
    expect(result.current.visible).toEqual([20, 21, 22]);
  });
});
