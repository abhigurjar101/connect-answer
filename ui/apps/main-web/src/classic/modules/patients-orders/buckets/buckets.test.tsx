import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const data = vi.hoisted(() => ({
  fetchOrders: vi.fn(),
  bulkAssign: vi.fn(),
  bulkMove: vi.fn(),
  fetchContact: vi.fn(),
  fetchItems: vi.fn(),
  markSeen: vi.fn(),
  fetchPolicies: vi.fn(),
}));

vi.mock("../../../../app/session", () => ({
  useSession: () => ({
    session: {
      user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
      tenants: [{ id: "t1", name: "Example Medical", role: "owner", lifecycle_status: "active" }],
    },
    signOut: vi.fn(),
  }),
}));
vi.mock("../../../../features/orders/api", async (original) => ({
  ...(await original<typeof import("../../../../features/orders/api")>()),
  fetchOrders: data.fetchOrders,
  bulkAssign: data.bulkAssign,
  bulkMove: data.bulkMove,
}));
vi.mock("../../../../features/contacts/api", async (original) => ({
  ...(await original<typeof import("../../../../features/contacts/api")>()),
  fetchContact: data.fetchContact,
}));
vi.mock("../../../../features/workqueue/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workqueue/api")>()),
  fetchItems: data.fetchItems,
  markSeen: data.markSeen,
}));
vi.mock("../../../../features/coverage/api", async (original) => ({
  ...(await original<typeof import("../../../../features/coverage/api")>()),
  fetchPolicies: data.fetchPolicies,
}));
vi.mock("../../../../features/workspace/api", () => ({
  fetchPeople: vi.fn().mockResolvedValue({ members: [{ user_id: "u2", email: "sam@example.test", full_name: "Sam Helper", role: "member", role_label: "Member", is_you: false }], invitations: [] }),
  fetchBranches: vi.fn().mockResolvedValue([]),
  fetchPersonAccess: vi.fn().mockRejectedValue(new Error("no")),
}));
vi.mock("../../../../features/intake/api", () => ({ fetchLists: vi.fn().mockResolvedValue({ groups: [], lists: [] }) }));

import { showClassic } from "../shared/testing";
import { BucketsPage } from "./BucketsPage";
import { InsuranceExpiryPage } from "./InsuranceExpiryPage";
import { NotificationsPage } from "./NotificationsPage";
import { UnassignedOrdersPage } from "./UnassignedOrdersPage";

const order = {
  id: "o1",
  contact_id: "c1",
  number: "1001",
  status: "open",
  order_type: "CP",
  branch_id: null,
  order_date: "2026-11-30",
  needed_date: "2026-12-10",
  self_pay: false,
  prescriber_name: "Dr. Example",
  prescriber_npi: "1234567890",
  external_id: "",
  items: [],
  created_at: "2026-11-30T15:00:00Z",
  updated_at: "2026-11-30T15:00:00Z",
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

const contact = { id: "c1", first_name: "Pat", last_name: "Exampleson", middle_name: "", dob: "1950-01-02", phone: "5550100142", mobile: "", work_phone: "", email: "", city: "", state: "", zip: "", label: "" };

afterEach(() => vi.clearAllMocks());

describe("order buckets", () => {
  it("loads the bucket named in the URL into the grid", async () => {
    data.fetchOrders.mockResolvedValue({ rows: [order], total: 1 });
    data.fetchContact.mockResolvedValue(contact);
    showClassic(<BucketsPage />, { at: "/b?status=on_hold" });
    expect(await screen.findByText("1001")).toBeTruthy();
    expect(await screen.findByText("Exampleson, Pat")).toBeTruthy();
    expect(data.fetchOrders).toHaveBeenCalledWith("t1", expect.objectContaining({ status: "on_hold" }));
  });

  it("assigns the selected unassigned orders with Bulk Action", async () => {
    data.fetchOrders.mockResolvedValue({ rows: [order], total: 1 });
    data.fetchContact.mockResolvedValue(contact);
    data.bulkAssign.mockResolvedValue({ results: [{ order_id: "o1", number: "1001", done: true, message: "" }], done: 1, refused: 0 });
    showClassic(<UnassignedOrdersPage />);
    expect(data.fetchOrders).toHaveBeenCalledWith("t1", expect.objectContaining({ unassigned: true }));
    fireEvent.click(await screen.findByLabelText("Select order 1001"));
    fireEvent.click(screen.getByRole("button", { name: "Bulk Action" }));
    fireEvent.click(screen.getByLabelText("Assigned To", { selector: "input" }));
    await screen.findAllByRole("option", { name: "Sam Helper" });
    fireEvent.change(screen.getByLabelText("Assigned To", { selector: "select" }), { target: { value: "u2" } });
    fireEvent.click(screen.getByRole("button", { name: "Update" }));
    await waitFor(() => expect(data.bulkAssign).toHaveBeenCalledWith("t1", ["o1"], "u2"));
  });
});

describe("other dashboard lists", () => {
  it("shows policies ending soon", async () => {
    const soon = new Date(Date.now() + 5 * 86_400_000).toISOString().slice(0, 10);
    data.fetchPolicies.mockResolvedValue({
      rows: [{ id: "p1", contact_id: "c1", level: "P", payer_name: "Example Health", member_id: "M1", group_number: "G1", plan_name: "", plan_type: "", relationship: "S", starts: "2026-01-01", ends: soon }],
      total: 1,
    });
    data.fetchContact.mockResolvedValue(contact);
    showClassic(<InsuranceExpiryPage />);
    expect(await screen.findByText("Example Health")).toBeTruthy();
    expect(screen.getByText("Primary")).toBeTruthy();
  });

  it("marks a notification as read", async () => {
    data.fetchItems.mockResolvedValue({
      rows: [
        {
          id: "i1",
          kind: "order_check",
          record_type: "order",
          record_id: "o1",
          summary: "Order 1001 needs a prescription",
          raised_by: "",
          raised_by_module: "orders",
          severity: "normal",
          state: "open",
          assigned_to: null,
          opened_at: new Date().toISOString(),
          closed_at: null,
          closed_by: null,
          resolution: "",
          seen: false,
          actions: [],
          settles_here: true,
        },
      ],
      total: 1,
      counts: { total: 1, by_kind: {}, by_severity: {}, by_raised_by: {} },
    });
    data.markSeen.mockResolvedValue({});
    showClassic(<NotificationsPage />);
    expect(await screen.findByText("Order 1001 needs a prescription")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Mark as Read/ }));
    await waitFor(() => expect(data.markSeen).toHaveBeenCalledWith("t1", "i1"));
  });
});
