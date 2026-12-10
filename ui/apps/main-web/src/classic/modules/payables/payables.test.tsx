import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

const ops = vi.hoisted(() => ({
  getPreferencesApiV1MePreferencesGet: vi.fn(),
  savePreferencesApiV1MePreferencesPut: vi.fn(),
  saveOrganizationDefaultsApiV1MePreferencesOrganizationPut: vi.fn(),
}));
const data = vi.hoisted(() => ({
  fetchBills: vi.fn(),
  fetchBill: vi.fn(),
  fetchBillBalance: vi.fn(),
  fetchBillHistory: vi.fn(),
  fetchVendors: vi.fn(),
  fetchVendor: vi.fn(),
  fetchVendorBalance: vi.fn(),
  fetchVendorHistory: vi.fn(),
  fetchLedger: vi.fn(),
  fetchPayments: vi.fn(),
  recordPayment: vi.fn(),
  addBill: vi.fn(),
  fetchPersonAccess: vi.fn(),
  fetchPeople: vi.fn(),
}));
const invoice = vi.hoisted(() => ({
  uploadInvoiceFile: vi.fn(),
  readPages: vi.fn(),
  billFromPages: vi.fn(),
  fetchLinksOfBills: vi.fn(),
  fetchLinks: vi.fn(),
  fetchAdjustments: vi.fn(),
  fetchReasons: vi.fn(),
  fetchBillFiles: vi.fn(),
  fetchNotes: vi.fn(),
  addNote: vi.fn(),
  fetchStatement: vi.fn(),
}));
vi.mock("@connect/api-contracts", () => ops);
vi.mock("../../../app/session", () => ({
  useSession: () => ({
    session: {
      user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
      tenants: [{ id: "t1", name: "Example Medical", role: "owner", lifecycle_status: "active" }],
    },
    signOut: vi.fn(),
  }),
}));
vi.mock("../../../features/payables/api", async (original) => ({
  ...(await original<typeof import("../../../features/payables/api")>()),
  fetchBills: data.fetchBills,
  fetchBill: data.fetchBill,
  fetchBillBalance: data.fetchBillBalance,
  fetchBillHistory: data.fetchBillHistory,
  fetchVendors: data.fetchVendors,
  fetchVendor: data.fetchVendor,
  fetchVendorBalance: data.fetchVendorBalance,
  fetchVendorHistory: data.fetchVendorHistory,
  fetchLedger: data.fetchLedger,
  fetchPayments: data.fetchPayments,
  recordPayment: data.recordPayment,
  addBill: data.addBill,
}));
vi.mock("../../../features/payables/invoiceApi", async (original) => ({
  ...(await original<typeof import("../../../features/payables/invoiceApi")>()),
  ...invoice,
}));
vi.mock("../../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../../features/workspace/api")>()),
  fetchPersonAccess: data.fetchPersonAccess,
  fetchPeople: data.fetchPeople,
}));

import { ApiError } from "../../../lib/api";
import { classicRoute } from "../../routes";

const vendor = {
  id: "v1",
  name: "Example Supply Co",
  code: "EXS",
  email: "",
  phone: "",
  addresses: [],
  terms_days: 30,
  currency: "USD",
  tax_form_received: true,
  has_remittance_note: false,
  remittance_secret_ref: "",
  active: true,
  created_at: "",
  updated_at: "",
  source: "manual",
};

const bill = {
  id: "b1",
  vendor_id: "v1",
  po_id: null,
  invoice_number: "INV-1001",
  bill_date: "2026-11-20",
  due_date: "2026-12-20",
  status: "approved",
  status_reason: "",
  currency: "USD",
  total: 40_000,
  gross: 42_500,
  adjusted: 2_500,
  notes: "",
  issues: [],
  scheduled_on: null,
  created_at: "2026-11-21T10:00:00Z",
  patient: { first_name: "Robin", last_name: "Example", gender: "female", dob: "1970-02-03", policy_number: "POL-12" },
  lines: [{ id: "l1", line_no: 1, po_line_id: null, description: "Wheelchair cushions", quantity: 4, unit_cost: 10_000, amount: 40_000, modifiers: ["NU"] }],
};

const link = {
  id: "k1",
  bill_id: "b1",
  bill_line_id: "l1",
  order_id: "o1",
  order_item_id: null,
  order_number: "ORD-000777",
  at: "2026-11-22T10:00:00Z",
  by_user: "u1",
  order_type: "wheelchair",
  patient_name: "Robin Example",
  claim_numbers: ["CLM-9"],
};

function show(path: string) {
  const router = createMemoryRouter([classicRoute(), { path: "/app/*", element: <p>New look home</p> }], { initialEntries: [path] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

function ready() {
  ops.getPreferencesApiV1MePreferencesGet.mockResolvedValue({
    preferences: [{ key: "ui", chosen: "classic", organization_default: null, effective: "classic" }],
    can_set_defaults: true,
  });
  data.fetchPersonAccess.mockRejectedValue(new ApiError(403, "permission_denied", "no"));
  data.fetchPeople.mockResolvedValue({ members: [{ user_id: "u1", full_name: "Avery Example", email: "avery@example.test" }], invitations: [] });
  data.fetchVendors.mockResolvedValue({ rows: [vendor], total: 1 });
  data.fetchBills.mockImplementation(async (_tenant: string, _search: unknown, statuses?: readonly string[]) =>
    statuses?.includes("approved") ? { rows: [bill], total: 1 } : { rows: [], total: 0 },
  );
  data.fetchBill.mockResolvedValue(bill);
  data.fetchBillBalance.mockResolvedValue(40_000);
  data.fetchBillHistory.mockResolvedValue([]);
  data.fetchPayments.mockResolvedValue({ rows: [], total: 0 });
  data.fetchVendor.mockResolvedValue(vendor);
  data.fetchVendorBalance.mockResolvedValue({ vendor_id: "v1", owed: 0, buckets: { current: 0 } });
  data.fetchVendorHistory.mockResolvedValue([
    { from_status: null, to_status: "active", at: "2026-11-01T10:00:00Z", origin: "person", by_user: "u1", reason: "added" },
    { from_status: "active", to_status: "active", at: "2026-11-02T10:00:00Z", origin: "person", by_user: "u1", reason: "changed: phone" },
  ]);
  data.fetchLedger.mockResolvedValue({ rows: [], total: 0 });
  invoice.fetchLinksOfBills.mockResolvedValue([link]);
  invoice.fetchLinks.mockResolvedValue([link]);
  invoice.fetchAdjustments.mockResolvedValue([{ id: "a1", bill_id: "b1", line_id: null, amount: 2_500, reason: "pricing", note: "Contract price", at: "2026-11-22T10:00:00Z", by_user: "u1" }]);
  invoice.fetchReasons.mockResolvedValue([{ code: "pricing", label: "Price differs from contract" }]);
  invoice.fetchBillFiles.mockResolvedValue([{ id: "f1", name: "inv.pdf", content_type: "application/pdf", size: 10, page_count: 1, status: "done", vendor_id: "v1", by_user: "u1", created_at: "", updated_at: "" }]);
  invoice.fetchNotes.mockResolvedValue([{ id: "n1", kind: "vendor", record_id: "v1", text: "Calls before delivery", at: "2026-11-03T10:00:00Z", by_user: "u1" }]);
  invoice.addNote.mockResolvedValue({ id: "n2" });
}

beforeAll(async () => {
  await import("../../shell/ClassicLayout");
  await import("./Payments");
  await import("./Vendors");
  await import("./BillEntry");
}, 60_000);

afterEach(() => {
  vi.clearAllMocks();
});

describe("classic AP", () => {
  it("lists approved bills under Pending Payment with the AP menu", async () => {
    ready();
    show("/classic/ap/apDashboard/apPayment");
    expect(await screen.findByRole("heading", { level: 1, name: "Pending Payment" }, { timeout: 10_000 })).toBeTruthy();
    const grid = document.body;
    expect(await within(grid).findByText("INV-1001", undefined, { timeout: 10_000 })).toBeTruthy();
    expect((await within(grid).findAllByText("Example Supply Co")).length).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: /Inbox/ })).toBeTruthy();
  }, 30_000);

  it("records a payment for a bill with its comments through the API", async () => {
    ready();
    data.recordPayment.mockResolvedValue({ id: "p1" });
    show("/classic/ap/apDashboard/apPayment?pay=b1");
    const form = await screen.findByRole("region", { name: "Payment Detail" }, { timeout: 10_000 });
    expect(within(form).getByLabelText("Paying now for invoice INV-1001")).toHaveProperty("value", "400.00");
    expect(within(form).getByLabelText(/^Status/)).toHaveProperty("value", "Paid");
    fireEvent.change(within(form).getByLabelText(/Check No\.\/Ref\. No\./), { target: { value: "CHK-77" } });
    fireEvent.change(within(form).getByLabelText(/Payment Date/), { target: { value: "2026-12-02" } });
    fireEvent.change(within(form).getByLabelText("Paying now for invoice INV-1001"), { target: { value: "150.00" } });
    fireEvent.change(within(form).getByLabelText(/Comments/), { target: { value: "Mailed with the March batch" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save & Post" }));
    await waitFor(() =>
      expect(data.recordPayment).toHaveBeenCalledWith("t1", {
        vendor_id: "v1",
        paid_on: "2026-12-02",
        method: "check",
        reference: "CHK-77",
        currency: "USD",
        comments: "Mailed with the March batch",
        lines: [{ bill_id: "b1", amount: 15_000 }],
      }),
    );
  }, 30_000);

  it("shows the claim, patient and order of each payable line", async () => {
    ready();
    show("/classic/ap/apDashboard/apPayable");
    expect(await screen.findByText("ORD-000777", undefined, { timeout: 10_000 })).toBeTruthy();
    expect(screen.getByText("CLM-9")).toBeTruthy();
    expect(screen.getByText("Robin Example")).toBeTruthy();
    expect(invoice.fetchLinksOfBills).toHaveBeenCalledWith("t1", ["b1"]);
  }, 30_000);

  it("names who recorded each paid payment", async () => {
    ready();
    data.fetchPayments.mockResolvedValue({
      rows: [{ id: "p1aaaaaa", vendor_id: "v1", paid_on: "2026-12-01", method: "check", reference: "CHK-1", currency: "USD", total: 100, lines: [{ bill_id: "b1", amount: 100 }], comments: "", recorded_by: "u1", voided_at: null, void_reason: "", created_at: "", source: "person" }],
      total: 1,
    });
    show("/classic/ap/apDashboard/apPaid");
    expect(await screen.findByText("CHK-1", undefined, { timeout: 10_000 })).toBeTruthy();
    await waitFor(() => expect(within(screen.getByText("CHK-1").closest("tr") as HTMLElement).getByText("Avery Example")).toBeTruthy());
  }, 30_000);

  it("shows a bill's adjustments, patient, linked orders and its invoice file", async () => {
    ready();
    show("/classic/ap/apDashboard/bills/b1");
    expect((await screen.findAllByText("$25.00", undefined, { timeout: 10_000 })).length).toBeGreaterThan(0);
    expect(screen.getByText("POL-12")).toBeTruthy();
    expect(await screen.findByText("Price differs from contract")).toBeTruthy();
    expect(await screen.findByText("CLM-9")).toBeTruthy();
    await waitFor(() => expect(screen.getByRole("button", { name: "View Invoice" })).toHaveProperty("disabled", false));
  }, 30_000);

  it("shows a facility's notes and audit trail", async () => {
    ready();
    show("/classic/ap/apDashboard/vendors/v1");
    expect((await screen.findAllByText("Calls before delivery", undefined, { timeout: 10_000 })).length).toBe(1);
    fireEvent.click(screen.getByRole("tab", { name: "Audit" }));
    expect(await screen.findByText("Changed: phone")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Notes" }));
    const notes = await screen.findByRole("region", { name: "Notes" });
    fireEvent.change(within(notes).getByLabelText(/Add Note/), { target: { value: "Prefers email" } });
    fireEvent.click(within(notes).getByRole("button", { name: "Save Note" }));
    await waitFor(() => expect(invoice.addNote).toHaveBeenCalledWith("t1", "vendor", "v1", "Prefers email"));
  }, 30_000);

  it("uploads an invoice file and opens the Invoice form with what was read", async () => {
    ready();
    invoice.uploadInvoiceFile.mockResolvedValue({ file: { id: "f9", name: "scan.pdf" }, pages: [{ number: 1, status: "waiting" }] });
    invoice.readPages.mockResolvedValue({ invoice_number: "RD-55", bill_date: "2026-11-30", vendor_name: "Example Supply Co", total: 1200, lines: [{ description: "Gel pad", quantity: 2, unit_cost: 600 }], pages: [1], found: [] });
    invoice.billFromPages.mockResolvedValue({ ...bill, id: "b9" });
    show("/classic/ap/apDashboard/apPayment");
    fireEvent.click(await screen.findByRole("button", { name: "Upload Invoice" }, { timeout: 10_000 }));
    const dialog = await screen.findByRole("dialog", { name: "Upload Invoice" });
    const input = dialog.querySelector("input[type=file]") as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["%PDF"], "scan.pdf", { type: "application/pdf" })] } });
    fireEvent.change(within(dialog).getByLabelText(/Notes/), { target: { value: "Came by fax" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Upload" }));
    const form = await screen.findByRole("region", { name: "Invoice Info" }, { timeout: 10_000 });
    expect(within(form).getByLabelText(/Invoice No/)).toHaveProperty("value", "RD-55");
    expect(within(form).getByLabelText("Description for line 1")).toHaveProperty("value", "Gel pad");
    await waitFor(() => expect(within(form).getByLabelText(/Facility/)).toHaveProperty("value", "v1"));
    fireEvent.change(within(form).getByLabelText("Modifiers for line 1"), { target: { value: "nu, kx" } });
    fireEvent.change(within(form).getByLabelText(/First Name/), { target: { value: "Robin" } });
    fireEvent.change(within(form).getByLabelText(/Policy Number/), { target: { value: "POL-12" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save & Next" }));
    await waitFor(() => expect(invoice.billFromPages).toHaveBeenCalled());
    const [, fileId, pages, entry] = invoice.billFromPages.mock.calls[0] as [string, string, number[], Record<string, unknown>];
    expect(fileId).toBe("f9");
    expect(pages).toEqual([1]);
    expect(entry).toMatchObject({
      vendor_id: "v1",
      invoice_number: "RD-55",
      notes: "Came by fax",
      not_duplicate: false,
      lines: [{ quantity: 2, unit_cost: 600, description: "Gel pad", modifiers: ["NU", "KX"] }],
      patient: { first_name: "Robin", last_name: "", gender: "", dob: null, policy_number: "POL-12" },
    });
  }, 30_000);

  it("says why nothing was read when reading invoices is not set up", async () => {
    ready();
    invoice.uploadInvoiceFile.mockResolvedValue({ file: { id: "f9", name: "scan.pdf" }, pages: [{ number: 1, status: "waiting" }] });
    invoice.readPages.mockRejectedValue(new ApiError(409, "conflict", "reading invoices is not set up: enter the bill by hand"));
    show("/classic/ap/apDashboard/apPayment");
    fireEvent.click(await screen.findByRole("button", { name: "Upload Invoice" }, { timeout: 10_000 }));
    const dialog = await screen.findByRole("dialog", { name: "Upload Invoice" });
    const input = dialog.querySelector("input[type=file]") as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["%PDF"], "scan.pdf", { type: "application/pdf" })] } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Upload" }));
    expect(await screen.findByText(/reading invoices is not set up/i, undefined, { timeout: 10_000 })).toBeTruthy();
  }, 30_000);
});
