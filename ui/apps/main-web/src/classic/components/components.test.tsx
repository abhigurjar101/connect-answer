import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { AddressBlock, EMPTY_ADDRESS, formatAddress, type AddressValue } from "./AddressBlock";
import { applyQuery, DataGrid, useGridQuery, type GridColumn, type GridQuery } from "./DataGrid";
import { ConfirmProvider, Dialog, useConfirm } from "./Dialog";
import { Checkbox, SelectField, TextField } from "./Fields";
import { FileUpload } from "./FileUpload";
import { OrderHeaderCard, PatientHeaderCard } from "./HeaderCards";
import { StatusChip, toneOf } from "./StatusChip";
import { Tabs } from "./Tabs";
import { ClassicToastProvider, useClassicToast } from "./Toasts";

interface Row {
  id: string;
  name: string;
  city: string;
  amount: number;
}

const ROWS: Row[] = Array.from({ length: 23 }, (_, index) => ({
  id: `r${index + 1}`,
  name: `Person ${String(index + 1).padStart(2, "0")}`,
  city: index % 2 ? "Austin" : "Boston",
  amount: (index * 7) % 10,
}));

const COLUMNS: GridColumn<Row>[] = [
  { id: "name", header: "Name" },
  { id: "city", header: "City", filter: { options: [{ value: "Austin", label: "Austin" }, { value: "Boston", label: "Boston" }] } },
  { id: "amount", header: "Amount", align: "right" },
  { id: "id", header: "Id", hidden: true },
];

const bodyRows = () => within(screen.getByRole("table")).getAllByRole("row").slice(2);

describe("DataGrid", () => {
  it("pages, sorts, filters and chooses columns on the client", () => {
    render(<DataGrid label="People" columns={COLUMNS} rows={ROWS} rowKey={(row) => row.id} defaultPageSize={10} />);
    expect(bodyRows()).toHaveLength(10);
    expect(screen.getByText("1 to 10 of 23")).toBeTruthy();
    expect(screen.queryByRole("columnheader", { name: "Id" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(screen.getByText("11 to 20 of 23")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Name" }));
    fireEvent.click(screen.getByRole("button", { name: "Name" }));
    expect(screen.getByRole("columnheader", { name: /Name/ }).getAttribute("aria-sort")).toBe("descending");
    expect(within(bodyRows()[0]!).getByText("Person 23")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Filter City"), { target: { value: "Austin" } });
    expect(screen.getByText("1 to 10 of 11")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Filter Name"), { target: { value: "person 0" } });
    expect(screen.getByText("1 to 4 of 4")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Grid Settings" }));
    fireEvent.click(screen.getByRole("button", { name: "Clear All Filters" }));
    expect(screen.getByText("1 to 10 of 23")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Grid Settings" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Id" }));
    expect(screen.getByRole("columnheader", { name: /Id/ })).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Items per page"), { target: { value: "25" } });
    expect(bodyRows()).toHaveLength(23);
  });

  it("asks the caller for each page in server mode", () => {
    const asked: GridQuery[] = [];
    function Server() {
      const { query, onQueryChange } = useGridQuery(10);
      asked.push(query);
      const page = applyQuery(ROWS, COLUMNS, query);
      return (
        <DataGrid
          label="People"
          columns={COLUMNS}
          rows={page.rows}
          total={page.total}
          query={query}
          onQueryChange={onQueryChange}
          rowKey={(row) => row.id}
        />
      );
    }
    render(<Server />);
    fireEvent.click(screen.getByRole("button", { name: "Last page" }));
    expect(asked.at(-1)).toMatchObject({ offset: 20, limit: 10 });
    expect(bodyRows()).toHaveLength(3);
    fireEvent.click(screen.getByRole("button", { name: "Amount" }));
    expect(asked.at(-1)).toMatchObject({ offset: 0, sort: { id: "amount", dir: "asc" } });
  });

  it("shows an error or the empty words instead of rows, and opens a row", () => {
    const open = vi.fn();
    const { rerender } = render(
      <DataGrid label="People" columns={COLUMNS} rows={[]} rowKey={(row) => row.id} emptyText="No patients" />,
    );
    expect(screen.getByText("No patients")).toBeTruthy();
    rerender(<DataGrid label="People" columns={COLUMNS} rows={[]} rowKey={(row) => row.id} error="You do not have access" />);
    expect(screen.getByText("You do not have access")).toBeTruthy();
    rerender(<DataGrid label="People" columns={COLUMNS} rows={ROWS.slice(0, 1)} rowKey={(row) => row.id} onRowClick={open} />);
    fireEvent.click(screen.getByText("Person 01"));
    expect(open).toHaveBeenCalledWith(ROWS[0]);
  });
});

describe("form fields", () => {
  it("labels fields, shows errors and marks what is coming soon", () => {
    render(
      <>
        <TextField label="First Name" required error="Required" defaultValue="" />
        <SelectField label="Gender" options={[{ value: "f", label: "Female" }]} placeholder="Select" soon />
        <Checkbox label="DND Active" />
      </>,
    );
    const first = screen.getByLabelText(/First Name/) as HTMLInputElement;
    expect(first.getAttribute("aria-invalid")).toBe("true");
    expect(screen.getByRole("alert").textContent).toBe("Required");
    expect((screen.getByLabelText(/Gender/) as HTMLSelectElement).disabled).toBe(true);
    expect(screen.getByText("Coming soon")).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: "DND Active" })).toBeTruthy();
  });

  it("keeps an address in the API's shape and checks the zip", () => {
    function Holder() {
      const [value, setValue] = useState<AddressValue>(EMPTY_ADDRESS);
      return <AddressBlock value={value} onChange={setValue} />;
    }
    render(<Holder />);
    fireEvent.change(screen.getByLabelText("Address 1"), { target: { value: "1 Main St" } });
    fireEvent.change(screen.getByLabelText("State"), { target: { value: "TX" } });
    fireEvent.change(screen.getByLabelText("Zip Code"), { target: { value: "123" } });
    expect(screen.getByRole("alert").textContent).toMatch(/12345/);
    fireEvent.change(screen.getByLabelText("Zip Code"), { target: { value: "73301" } });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(formatAddress({ line1: "1 Main St", city: "Austin", state: "TX", postal_code: "73301" })).toBe(
      "1 Main St, Austin, TX 73301",
    );
  });

  it("keeps the address's time zone as the code the API keeps", () => {
    const changed: AddressValue[] = [];
    const { rerender } = render(<AddressBlock value={{ ...EMPTY_ADDRESS, timezone: "" }} onChange={(next) => changed.push(next)} showTimezone />);
    const zone = screen.getByLabelText("Timezone") as HTMLSelectElement;
    expect(zone.disabled).toBe(false);
    expect(screen.queryByText("Coming soon")).toBeNull();
    fireEvent.change(zone, { target: { value: "America/Chicago" } });
    expect(changed.at(-1)?.timezone).toBe("America/Chicago");
    rerender(<AddressBlock value={{ ...EMPTY_ADDRESS, timezone: "EST" }} onChange={() => undefined} showTimezone timezoneOptions={[{ value: "CST", label: "Central" }]} />);
    // The organization's own list, and a saved code it does not have still shows.
    expect(screen.getByRole("option", { name: "Central" })).toBeTruthy();
    expect((screen.getByLabelText("Timezone") as HTMLSelectElement).value).toBe("EST");
  });
});

describe("tabs, dialogs and toasts", () => {
  it("opens tabs by click and arrow keys", () => {
    render(
      <Tabs
        label="Order"
        items={[
          { id: "info", label: "Order Info", content: <p>Info here</p> },
          { id: "notes", label: "Order Notes", content: <p>Notes here</p> },
          { id: "audit", label: "Order Audit", content: <p>Audit here</p>, hidden: true },
        ]}
      />,
    );
    expect(screen.getByText("Info here")).toBeTruthy();
    expect(screen.queryByRole("tab", { name: "Order Audit" })).toBeNull();
    fireEvent.keyDown(screen.getByRole("tab", { name: "Order Info" }), { key: "ArrowRight" });
    expect(screen.getByText("Notes here")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Order Info" }));
    expect(screen.getByRole("tab", { name: "Order Info" }).getAttribute("aria-selected")).toBe("true");
  });

  it("asks for confirmation and answers the promise", async () => {
    const answers: boolean[] = [];
    function Asker() {
      const confirm = useConfirm();
      return (
        <button type="button" onClick={() => void confirm({ message: "Void this claim?", danger: true }).then((yes) => answers.push(yes))}>
          Void
        </button>
      );
    }
    render(
      <ConfirmProvider>
        <Asker />
      </ConfirmProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Void" }));
    expect(screen.getByRole("dialog", { name: "Confirmation" })).toBeTruthy();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Yes" })));
    fireEvent.click(screen.getByRole("button", { name: "Void" }));
    await act(async () => fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" }));
    expect(answers).toEqual([true, false]);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes a dialog with its close button", () => {
    const close = vi.fn();
    render(
      <Dialog title="Add Note" onClose={close}>
        <p>Body</p>
      </Dialog>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(close).toHaveBeenCalled();
  });

  it("shows toasts by tone and closes them by themselves", () => {
    vi.useFakeTimers();
    function Saver() {
      const toast = useClassicToast();
      return (
        <>
          <button type="button" onClick={() => toast.success("Saved successfully.")}>
            Save
          </button>
          <button type="button" onClick={() => toast.error("Something went wrong.")}>
            Fail
          </button>
        </>
      );
    }
    render(
      <ClassicToastProvider>
        <Saver />
      </ClassicToastProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    fireEvent.click(screen.getByRole("button", { name: "Fail" }));
    expect(screen.getByRole("status").getAttribute("data-tone")).toBe("success");
    expect(screen.getByRole("alert").textContent).toContain("Something went wrong.");
    act(() => vi.advanceTimersByTime(4500));
    expect(screen.queryByText("Saved successfully.")).toBeNull();
    expect(screen.getByText("Something went wrong.")).toBeTruthy();
    vi.useRealTimers();
  });
});

describe("upload, header cards and chips", () => {
  it("passes good files on and names the refused ones", () => {
    const take = vi.fn();
    const { container } = render(<FileUpload onFiles={take} accept=".pdf" maxMb={1} />);
    const input = container.querySelector("input[type=file]") as HTMLInputElement;
    const pdf = new File(["x"], "rx.pdf", { type: "application/pdf" });
    const exe = new File(["x"], "tool.exe", { type: "application/octet-stream" });
    const big = new File([new Uint8Array(2 * 1024 * 1024)], "big.pdf", { type: "application/pdf" });
    fireEvent.change(input, { target: { files: [pdf, exe, big] } });
    expect(take).toHaveBeenCalledWith([pdf]);
    expect(screen.getByText(/tool.exe: this kind of file is not accepted/)).toBeTruthy();
    expect(screen.getByText(/big.pdf: larger than 1 MB/)).toBeTruthy();
  });

  it("shows the patient and order header facts that are given", () => {
    render(
      <>
        <PatientHeaderCard name="Jamie Example" dateOfBirth="01/02/1960" mobile="555-0100" />
        <OrderHeaderCard number="1001" status="on_hold" statusLabel="On hold" type="CPAP" />
      </>,
    );
    const patient = screen.getByRole("region", { name: "Patient Jamie Example" });
    expect(within(patient).getByText("555-0100")).toBeTruthy();
    expect(within(patient).queryByText("Email:")).toBeNull();
    const order = screen.getByRole("region", { name: "Order 1001" });
    expect(within(order).getByText("On hold").getAttribute("data-tone")).toBe("warning");
  });

  it("tints a status by what it means", () => {
    expect(toneOf("Completed")).toBe("success");
    expect(toneOf("cancelled")).toBe("error");
    expect(toneOf("on_hold")).toBe("warning");
    expect(toneOf("open")).toBe("info");
    render(<StatusChip status="in_review" />);
    expect(screen.getByText("In review")).toBeTruthy();
  });
});
