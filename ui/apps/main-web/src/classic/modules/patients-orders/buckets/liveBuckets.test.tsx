import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const data = vi.hoisted(() => ({
  fetchOrders: vi.fn(),
  fetchOrder: vi.fn(),
  saveOrder: vi.fn(),
  fetchContact: vi.fn(),
  fetchItems: vi.fn(),
  fetchGridFacts: vi.fn(),
  saveOrderDetailValues: vi.fn(),
  bulkFields: vi.fn(),
  fetchNotes: vi.fn(),
  closeNote: vi.fn(),
  fetchOutbound: vi.fn(),
  fetchInbound: vi.fn(),
  fetchConnections: vi.fn(),
  retryOutbound: vi.fn(),
  fetchSignatures: vi.fn(),
  fetchProMembers: vi.fn(),
  fetchDeposits: vi.fn(),
  fetchPayments: vi.fn(),
  fetchRemittances: vi.fn(),
  apiCall: vi.fn(),
  openPatientChat: vi.fn(),
  fetchPosts: vi.fn(),
  markRead: vi.fn(),
  writePost: vi.fn(),
  fetchMessages: vi.fn(),
  fetchAppointments: vi.fn(),
  fetchDocuments: vi.fn(),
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
vi.mock("../../../../lib/api", async (original) => ({
  ...(await original<typeof import("../../../../lib/api")>()),
  apiCall: data.apiCall,
}));
vi.mock("../../../../features/orders/api", async (original) => ({
  ...(await original<typeof import("../../../../features/orders/api")>()),
  fetchOrders: data.fetchOrders,
  fetchOrder: data.fetchOrder,
  saveOrder: data.saveOrder,
}));
vi.mock("../../../../features/orders/gridApi", () => ({ fetchGridFacts: data.fetchGridFacts, saveOrderDetailValues: data.saveOrderDetailValues }));
vi.mock("../../../../features/orders/deskApi", () => ({ bulkFields: data.bulkFields, fetchNotes: data.fetchNotes, closeNote: data.closeNote }));
vi.mock("../../../../features/contacts/api", async (original) => ({
  ...(await original<typeof import("../../../../features/contacts/api")>()),
  fetchContact: data.fetchContact,
}));
vi.mock("../../../../features/workqueue/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workqueue/api")>()),
  fetchItems: data.fetchItems,
}));
vi.mock("../../../../features/integrations/api", async (original) => ({
  ...(await original<typeof import("../../../../features/integrations/api")>()),
  fetchOutbound: data.fetchOutbound,
  fetchInbound: data.fetchInbound,
  fetchConnections: data.fetchConnections,
  retryOutbound: data.retryOutbound,
}));
vi.mock("../../../../features/portal/proApi", () => ({ fetchSignatures: data.fetchSignatures, fetchProMembers: data.fetchProMembers }));
vi.mock("../../../../features/billing/api", async (original) => ({
  ...(await original<typeof import("../../../../features/billing/api")>()),
  fetchDeposits: data.fetchDeposits,
  fetchPayments: data.fetchPayments,
  fetchRemittances: data.fetchRemittances,
}));
vi.mock("../../../../features/chat/api", () => ({
  openPatientChat: data.openPatientChat,
  fetchPosts: data.fetchPosts,
  markRead: data.markRead,
  writePost: data.writePost,
}));
vi.mock("../../../../features/messaging/api", async (original) => ({
  ...(await original<typeof import("../../../../features/messaging/api")>()),
  fetchMessages: data.fetchMessages,
}));
vi.mock("../../../../features/scheduling/api", async (original) => ({
  ...(await original<typeof import("../../../../features/scheduling/api")>()),
  fetchAppointments: data.fetchAppointments,
}));
vi.mock("../../../../features/documents/api", async (original) => ({
  ...(await original<typeof import("../../../../features/documents/api")>()),
  fetchDocuments: data.fetchDocuments,
}));
vi.mock("../../../../features/crm/api", () => ({ fetchAccounts: vi.fn().mockResolvedValue({ rows: [{ id: "a1", name: "Example Clinic" }], total: 1 }) }));
vi.mock("../../../../features/directory/api", () => ({
  fetchPeople: vi.fn().mockResolvedValue({ rows: [{ id: "d1", first_name: "Dana", last_name: "Example", npi: "1112223334", active: true }], total: 1 }),
}));
vi.mock("../../../../features/inventory/api", () => ({
  fetchLocations: vi.fn().mockResolvedValue([{ id: "w1", name: "Main Warehouse", kind: "warehouse", active: true }]),
}));
vi.mock("../../../../features/workspace/api", () => ({
  fetchPeople: vi.fn().mockResolvedValue({ members: [{ user_id: "u2", email: "sam@example.test", full_name: "Sam Helper", role: "member", role_label: "Member", is_you: false }], invitations: [] }),
  fetchBranches: vi.fn().mockResolvedValue([]),
  fetchPersonAccess: vi.fn().mockRejectedValue(new Error("no")),
}));
vi.mock("../../../../features/intake/api", () => ({ fetchLists: vi.fn().mockResolvedValue({ groups: [], lists: [] }) }));

import { showClassic } from "../shared/testing";
import { BucketsPage } from "./BucketsPage";
import { ClosedDashboardPage } from "./ClosedDashboardPage";
import { NotificationsPage } from "./NotificationsPage";
import { chosenAppointment } from "./PatientTabs";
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
  owner_id: "u2",
  warehouse_id: null,
  purpose: "delivery",
  from_order_id: null,
  made_from: "",
  approval: "",
  approval_by: null,
  approval_at: null,
  approval_note: "",
};

const contact = { id: "c1", first_name: "Pat", last_name: "Exampleson", middle_name: "", dob: "1950-01-02", phone: "5550100142", mobile: "5550100199", work_phone: "", email: "", city: "", state: "", zip: "", label: "CA-7", branch_id: null };

const facts = new Map([["o1", { order_id: "o1", primary_insurance: "Example Health", secondary_insurance: "", referral_source: "Example Clinic", last_comment: "Called the patient", last_comment_at: null }]]);

afterEach(() => vi.clearAllMocks());

describe("bucket grid", () => {
  it("asks for the grid's extra columns and shows the order owner", async () => {
    data.fetchOrders.mockResolvedValue({ rows: [order], total: 1 });
    data.fetchContact.mockResolvedValue(contact);
    data.fetchGridFacts.mockResolvedValue(facts);
    showClassic(<BucketsPage />, { at: "/b?status=open" });
    expect(await screen.findByText("1001")).toBeTruthy();
    await waitFor(() => expect(data.fetchGridFacts).toHaveBeenCalledWith("t1", ["o1"]));
    expect(await screen.findByText("Sam Helper")).toBeTruthy();
  });

  it("sets the warehouse, Billing/Setup date, doctor and note status with Bulk Action", async () => {
    data.fetchOrders.mockResolvedValue({ rows: [order], total: 1 });
    data.fetchContact.mockResolvedValue(contact);
    data.fetchGridFacts.mockResolvedValue(facts);
    data.bulkFields.mockResolvedValue({ results: [{ order_id: "o1", number: "1001", done: true, message: "" }], done: 1, refused: 0 });
    data.saveOrderDetailValues.mockResolvedValue({});
    data.saveOrder.mockResolvedValue(order);
    data.fetchNotes.mockResolvedValue({ open: [{ id: "n1" }], closed: [], rules: [] });
    data.closeNote.mockResolvedValue({});
    showClassic(<UnassignedOrdersPage />);
    fireEvent.click(await screen.findByLabelText("Select order 1001"));
    fireEvent.click(screen.getByRole("button", { name: "Bulk Action" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByLabelText("Warehouse", { selector: "input" }));
    await within(dialog).findByRole("option", { name: "Main Warehouse" });
    fireEvent.change(within(dialog).getByLabelText("Warehouse", { selector: "select" }), { target: { value: "w1" } });
    fireEvent.click(within(dialog).getByLabelText("Billing/Setup Date", { selector: "input[type=checkbox]" }));
    fireEvent.change(within(dialog).getByLabelText("Billing/Setup Date", { selector: "input:not([type=checkbox])" }), { target: { value: "2026-12-01" } });
    fireEvent.click(within(dialog).getByLabelText("Doctor", { selector: "input" }));
    await within(dialog).findByRole("option", { name: "Dana Example (1112223334)" });
    fireEvent.change(within(dialog).getByLabelText("Doctor", { selector: "select" }), { target: { value: "d1" } });
    fireEvent.click(within(dialog).getByLabelText("Note Status", { selector: "input" }));
    fireEvent.change(within(dialog).getByLabelText("Note Status", { selector: "select" }), { target: { value: "closed" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Update" }));
    await waitFor(() => expect(data.closeNote).toHaveBeenCalledWith("t1", "o1", "n1"));
    expect(data.bulkFields).toHaveBeenCalledWith("t1", { order_ids: ["o1"], set_fields: ["warehouse_id"], warehouse_id: "w1" });
    expect(data.saveOrderDetailValues).toHaveBeenCalledWith("t1", "o1", { billing_setup_date: "2026-12-01" });
    expect(data.saveOrder).toHaveBeenCalledWith("t1", "o1", expect.objectContaining({ prescriber_name: "Dana Example", prescriber_npi: "1112223334" }));
  });
});

describe("sync history and SEP stream", () => {
  it("lists what went to the connected systems and retries a failed one", async () => {
    data.fetchConnections.mockResolvedValue({ rows: [{ id: "k1", name: "Example Hospital" }], total: 1 });
    data.fetchOutbound.mockResolvedValue({
      rows: [{ id: "m1", connection_id: "k1", kind: "order.completed", external_id: "", status: "failed", status_reason: "", record_type: "order", record_id: "o1", attempts: 3, next_attempt_at: null, last_attempt_at: "2026-12-01T10:00:00Z", last_error: "The partner refused it", partner_reference: "", sent_at: null, created_at: "2026-12-01T09:00:00Z", updated_at: "2026-12-01T10:00:00Z" }],
      total: 1,
    });
    data.fetchInbound.mockResolvedValue({ rows: [], total: 0 });
    data.fetchOrder.mockResolvedValue(order);
    data.fetchContact.mockResolvedValue(contact);
    data.retryOutbound.mockResolvedValue({});
    showClassic(<BucketsPage />, { at: "/b?view=syncHistory" });
    expect(await screen.findByText("Example Hospital")).toBeTruthy();
    expect(screen.getByText("The partner refused it")).toBeTruthy();
    expect(await screen.findByText("Exampleson, Pat")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(data.retryOutbound).toHaveBeenCalledWith("t1", "m1"));
  });

  it("lists the paperwork sent to doctors to sign", async () => {
    data.fetchSignatures.mockResolvedValue({
      requests: [
        {
          id: "s1",
          doctor_id: "d1",
          order_id: "o1",
          paper_id: "p1",
          document_id: "doc1",
          status: "signed",
          status_label: "Signed",
          sent_at: "2026-12-01T09:00:00Z",
          note: "",
          decided_at: "2026-12-02T09:00:00Z",
          reason: "",
          signed_document_id: "doc2",
          paper: { id: "p1", order_id: "o1", order_number: "1001", kind: "cmn", kind_label: "CMN", state: "signed", state_label: "Signed", contact_id: "c1", patient_name: "Pat Exampleson", patient_dob: "", signed_on: null, valid_until: null },
        },
      ],
      total: 1,
    });
    data.fetchProMembers.mockResolvedValue({ members: [{ id: "pm1", directory_id: "d1", directory_name: "Dana Example", name: "Dana Example" }] });
    data.fetchOrder.mockResolvedValue(order);
    showClassic(<BucketsPage />, { at: "/b?view=sepStream" });
    expect(await screen.findByText("Pat Exampleson")).toBeTruthy();
    expect(screen.getByText("Signed copy")).toBeTruthy();
    expect(screen.getAllByText("Dana Example").length).toBe(2);
  });
});

describe("closed dashboard audit", () => {
  it("opens a deposit's change trail", async () => {
    data.fetchOrders.mockResolvedValue({ rows: [], total: 0 });
    data.fetchPayments.mockResolvedValue({ rows: [], total: 0 });
    data.fetchRemittances.mockResolvedValue({ rows: [], total: 0 });
    data.fetchDeposits.mockResolvedValue({
      rows: [{ id: "dep1", number: "D-1", deposited_on: "2026-12-01", branch_id: null, status: "closed", closed_at: "2026-12-02T10:00:00Z", note: "" }],
      total: 1,
    });
    data.apiCall.mockResolvedValue({ changes: [{ id: "ch1", occurred_at: "2026-12-02T10:00:00Z", actor_kind: "user", actor_id: "u2", action: "changed", fields: ["status"] }], total: 1 });
    showClassic(<ClosedDashboardPage />, { at: "/c?bucket=deposit" });
    fireEvent.click(await screen.findByRole("button", { name: "Audit of Deposit D-1" }));
    expect(await screen.findByText("Changed")).toBeTruthy();
    expect(data.apiCall).toHaveBeenCalledWith(expect.stringContaining("/tenants/t1/audit/changes?record_type=billing_deposits&record_id=dep1"));
  });
});

describe("notifications", () => {
  it("filters patient notifications by the patient's mobile", async () => {
    const item = (id: string, recordId: string, summary: string) => ({
      id,
      kind: "order_check",
      record_type: "order",
      record_id: recordId,
      summary,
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
    });
    data.fetchItems.mockResolvedValue({ rows: [item("i1", "o1", "First order needs a paper"), item("i2", "o2", "Second order needs a paper")], total: 2, counts: {} });
    data.fetchOrder.mockImplementation((_t: string, id: string) => Promise.resolve({ ...order, id, contact_id: id === "o1" ? "c1" : "c2" }));
    data.fetchContact.mockImplementation((_t: string, id: string) => Promise.resolve(id === "c1" ? contact : { ...contact, id: "c2", mobile: "5550100000", phone: "" }));
    showClassic(<NotificationsPage />);
    expect(await screen.findByText("Second order needs a paper")).toBeTruthy();
    fireEvent.change(screen.getAllByLabelText("Mobile")[0]!, { target: { value: "(555) 010-0199" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Search" })[0]!);
    expect(await screen.findByText("First order needs a paper")).toBeTruthy();
    expect(screen.queryByText("Second order needs a paper")).toBeNull();
  });
});

describe("patient dashboard tabs", () => {
  it("picks the next open appointment", () => {
    const at = (iso: string, status: string) => ({ starts_at: iso, status }) as Parameters<typeof chosenAppointment>[0][number];
    const later = new Date(Date.now() + 86_400_000).toISOString();
    expect(chosenAppointment([at("2020-01-01T00:00:00Z", "done"), at(later, "booked")])?.starts_at).toBe(later);
    expect(chosenAppointment([at("2020-01-01T00:00:00Z", "done")])?.status).toBe("done");
    expect(chosenAppointment([])).toBeUndefined();
  });

  it("shows the appointment, the patient's team channel and the messages with the patient", async () => {
    data.fetchOrders.mockResolvedValue({ rows: [order], total: 1 });
    data.fetchContact.mockResolvedValue(contact);
    data.fetchDocuments.mockResolvedValue({ rows: [], total: 0 });
    data.fetchAppointments.mockResolvedValue({ rows: [{ id: "ap1", starts_at: new Date(Date.now() + 86_400_000).toISOString(), local_starts: "12/20/2026 9:00 AM", status: "booked" }], total: 1 });
    data.openPatientChat.mockResolvedValue({ id: "ch1", archived: false });
    data.fetchPosts.mockResolvedValue({ posts: [{ id: "post1", author_name: "Sam Helper", body: "Delivery moved to Friday", created_at: "2026-12-01T10:00:00Z", deleted: false }], more: false });
    data.markRead.mockResolvedValue(undefined);
    data.writePost.mockResolvedValue({});
    data.fetchMessages.mockResolvedValue({ rows: [{ id: "msg1", direction: "in", channel: "text", status: "received", body: "Thanks, see you then", created_at: "2026-12-01T11:00:00Z", sent_at: null, problem: "" }], total: 1 });
    showClassic(<BucketsPage />, { at: "/b?status=open&view=patient" });
    fireEvent.click(await screen.findByRole("button", { name: /Pat Exampleson \(1001\)/ }));
    expect(await screen.findByText("12/20/2026 9:00 AM (Booked)")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "My Team" }));
    expect(await screen.findByText("Delivery moved to Friday")).toBeTruthy();
    expect(data.openPatientChat).toHaveBeenCalledWith("t1", "c1", "team");
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "Driver confirmed" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(data.writePost).toHaveBeenCalledWith("t1", "ch1", { body: "Driver confirmed", mentions: [], everyone: false }));
    fireEvent.click(screen.getByRole("tab", { name: "External" }));
    expect(await screen.findByText("Thanks, see you then")).toBeTruthy();
    expect(data.fetchMessages).toHaveBeenCalledWith("t1", { contact_id: "c1", limit: 100 });
  });
});
