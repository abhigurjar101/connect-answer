import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const data = vi.hoisted(() => ({
  fetchOrder: vi.fn(),
  saveOrder: vi.fn(),
  addOrder: vi.fn(),
  assignOrder: vi.fn(),
  fetchHistory: vi.fn(),
  fetchContact: vi.fn(),
  setOwner: vi.fn(),
  setWarehouse: vi.fn(),
  saveDetails: vi.fn(),
}));

vi.mock("../../../../app/session", () => ({
  useSession: () => ({
    session: {
      user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
      tenants: [{ id: "t1", name: "Example Medical", role: "owner", lifecycle_status: "active" }],
    },
    signOut: () => undefined,
  }),
}));
vi.mock("@connect/api-contracts", async (original) => ({
  ...(await original<typeof import("@connect/api-contracts")>()),
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet: vi.fn().mockResolvedValue({ lists: [] }),
}));
vi.mock("../../../../features/orders/api", async (original) => ({
  ...(await original<typeof import("../../../../features/orders/api")>()),
  fetchOrder: data.fetchOrder,
  saveOrder: data.saveOrder,
  addOrder: data.addOrder,
  assignOrder: data.assignOrder,
  fetchHistory: data.fetchHistory,
}));
vi.mock("../../../../features/orders/deskApi", async (original) => ({
  ...(await original<typeof import("../../../../features/orders/deskApi")>()),
  setOwner: data.setOwner,
  setWarehouse: data.setWarehouse,
  saveDetails: data.saveDetails,
}));
vi.mock("../../../../features/inventory/api", async (original) => ({
  ...(await original<typeof import("../../../../features/inventory/api")>()),
  fetchLocations: vi.fn().mockResolvedValue([{ id: "w1", name: "North Warehouse", active: true }]),
}));
vi.mock("../../../../features/contacts/api", async (original) => ({
  ...(await original<typeof import("../../../../features/contacts/api")>()),
  fetchContact: data.fetchContact,
  fetchContacts: vi.fn().mockResolvedValue({ rows: [], total: 0 }),
}));
vi.mock("../../../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workspace/api")>()),
  fetchPeople: vi.fn().mockResolvedValue({ members: [{ user_id: "u1", email: "avery@example.test", full_name: "Avery Example", role: "owner", role_label: "Owner", is_you: true }], invitations: [] }),
  fetchBranches: vi.fn().mockResolvedValue([{ id: "b1", name: "Main Branch", active: true }]),
  fetchPersonAccess: vi.fn().mockRejectedValue(new Error("not allowed")),
}));
vi.mock("../../../../features/billing/api", async (original) => ({
  ...(await original<typeof import("../../../../features/billing/api")>()),
  fetchOrderPrices: vi.fn().mockResolvedValue({ order_id: "o1", payer_id: "", items: [] }),
}));
vi.mock("../../../../features/scheduling/api", async (original) => ({
  ...(await original<typeof import("../../../../features/scheduling/api")>()),
  fetchAppointments: vi.fn().mockResolvedValue({ rows: [], total: 0 }),
}));

import { showClassic } from "../shared/testing";
import { OrderAddPage } from "./OrderAddPage";
import { OrderPage } from "./OrderPage";

const order = {
  id: "o1",
  contact_id: "c1",
  number: "1001",
  status: "open",
  order_type: "CP",
  branch_id: "b1",
  order_date: "2026-12-01",
  needed_date: "2026-12-10",
  self_pay: false,
  prescriber_name: "Dr. Sample",
  prescriber_npi: "1234567893",
  external_id: "",
  items: [{ id: "i1", code: "E0601", quantity: 1, charge_cents: 50000, authorization_required: null, price_type: "R", modifiers: ["RR"] }],
  created_at: "2026-12-01T15:00:00Z",
  updated_at: "2026-12-01T15:00:00Z",
  status_changed_at: null,
  created_by: null,
  updated_by: null,
  source: "person",
  assignee_id: null,
  purpose: "delivery",
  from_order_id: null,
  made_from: "",
  approval: "",
  approval_by: null,
  approval_at: null,
  approval_note: "",
};

const patient = {
  id: "c1",
  first_name: "Pat",
  last_name: "Exampleson",
  middle_name: "",
  dob: "1960-02-03",
  phone: "5550100142",
  mobile: "",
  email: "",
  address: "1 Test Way",
  address2: "",
  city: "Testville",
  state: "TX",
  zip: "75001",
  label: "",
  do_not_contact: false,
};

afterEach(() => vi.clearAllMocks());

describe("classic order page", () => {
  it("shows the order and patient headers and the old tabs", async () => {
    data.fetchOrder.mockResolvedValue(order);
    data.fetchContact.mockResolvedValue(patient);
    showClassic(<OrderPage />, { at: "/o/o1", path: "/o/:orderId" });
    expect(await screen.findByLabelText("Order 1001")).toBeTruthy();
    expect(await screen.findByLabelText("Patient Exampleson, Pat")).toBeTruthy();
    const tabs = screen.getByRole("tablist", { name: "Order" });
    for (const label of ["Summary", "Order Information", "Clinical Information", "Delivery Instructions", "Rx/CMN", "Order Notes", "Billing Validations", "Order Audit"]) {
      expect(within(tabs).getByRole("tab", { name: label })).toBeTruthy();
    }
    expect(within(tabs).getByRole("tab", { name: "Order Information" }).getAttribute("aria-selected")).toBe("true");
    expect(await screen.findByText("E0601")).toBeTruthy();
  }, 20_000);

  it("saves Order Information through the orders API", async () => {
    data.fetchOrder.mockResolvedValue(order);
    data.fetchContact.mockResolvedValue(patient);
    data.saveOrder.mockResolvedValue({ ...order, external_id: "LEG-9" });
    showClassic(<OrderPage />, { at: "/o/o1?tab=orderInfo", path: "/o/:orderId" });
    const legacy = await screen.findByLabelText("Order Legacy ID");
    fireEvent.change(legacy, { target: { value: "LEG-9" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(data.saveOrder).toHaveBeenCalled());
    const [tenantId, orderId, body] = data.saveOrder.mock.calls[0]!;
    expect(tenantId).toBe("t1");
    expect(orderId).toBe("o1");
    expect(body).toMatchObject({ contact_id: "c1", external_id: "LEG-9", order_type: "CP", branch_id: "b1" });
    expect(data.assignOrder).not.toHaveBeenCalled();
  });

  it("opens the audit tab from the address", async () => {
    data.fetchOrder.mockResolvedValue(order);
    data.fetchContact.mockResolvedValue(patient);
    data.fetchHistory.mockResolvedValue([{ from_status: null, to_status: "open", at: "2026-12-01T15:00:00Z", by_user: "u1", by_module: "orders", reason: "Created" }]);
    showClassic(<OrderPage />, { at: "/o/o1?tab=orderAudit", path: "/o/:orderId" });
    expect(await screen.findByText("Created")).toBeTruthy();
  });
});

describe("classic add order", () => {
  it("adds an order for the patient and opens it", async () => {
    data.fetchContact.mockResolvedValue(patient);
    data.addOrder.mockResolvedValue({ ...order, id: "o9" });
    showClassic(<OrderAddPage />, { at: "/add?contactId=c1", path: "/add" });
    expect(await screen.findByText("Exampleson, Pat")).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/^Order Type/), { target: { value: "CP" } });
    await waitFor(() => expect(screen.getByRole("option", { name: "Main Branch" })).toBeTruthy());
    fireEvent.change(screen.getByLabelText(/^Branch/), { target: { value: "b1" } });
    await waitFor(() => expect(screen.getAllByRole("option", { name: "Avery Example" }).length).toBeGreaterThan(0));
    fireEvent.change(screen.getByLabelText(/^Order Owner/), { target: { value: "u1" } });
    await waitFor(() => expect(screen.getByRole("option", { name: "North Warehouse" })).toBeTruthy());
    fireEvent.change(screen.getByLabelText(/^Warehouse/), { target: { value: "w1" } });
    fireEvent.change(screen.getByLabelText(/^STAT/), { target: { value: "Yes" } });
    fireEvent.change(screen.getByLabelText(/^Order \/ Scheduling Instructions/), { target: { value: "Call first" } });
    fireEvent.change(screen.getByLabelText("HCPCS"), { target: { value: "e0601" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(data.addOrder).toHaveBeenCalled());
    await waitFor(() => expect(data.saveDetails).toHaveBeenCalledWith("t1", "o9", { stat: "Yes", scheduling_instructions: "Call first" }));
    expect(data.setOwner).toHaveBeenCalledWith("t1", "o9", "u1");
    expect(data.setWarehouse).toHaveBeenCalledWith("t1", "o9", "w1");

    expect(data.addOrder.mock.calls[0]![1]).toMatchObject({
      contact_id: "c1",
      order_type: "CP",
      branch_id: "b1",
      items: [{ code: "E0601", quantity: 1 }],
    });
    expect(await screen.findByText("Somewhere else")).toBeTruthy();
  });

  it("asks for the order type before saving", async () => {
    data.fetchContact.mockResolvedValue(patient);
    showClassic(<OrderAddPage />, { at: "/add?contactId=c1", path: "/add" });
    await screen.findByText("Exampleson, Pat");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Order Type is required.")).toBeTruthy();
    expect(data.addOrder).not.toHaveBeenCalled();
  });
});
