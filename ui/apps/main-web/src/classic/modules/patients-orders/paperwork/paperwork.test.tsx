import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const data = vi.hoisted(() => ({
  fetchOrders: vi.fn(),
  fetchOrder: vi.fn(),
  fetchPapers: vi.fn(),
  addPaper: vi.fn(),
  requestPaper: vi.fn(),
  assignOrder: vi.fn(),
  fetchInsurance: vi.fn(),
  fetchMedical: vi.fn(),
  fetchPaperHistory: vi.fn(),
  fetchContact: vi.fn(),
  fetchAuthorizations: vi.fn(),
  fetchAuthorization: vi.fn(),
  saveAuthorization: vi.fn(),
  saveAuthLines: vi.fn(),
  linkAuthorizationOrder: vi.fn(),
  fetchPolicies: vi.fn(),
  fetchRxDrafts: vi.fn(),
  addRxDraft: vi.fn(),
  printRxDraft: vi.fn(),
  openPrescribing: vi.fn(),
  fetchDirectoryPeople: vi.fn(),
  fetchPersonPlaces: vi.fn(),
  fetchMessages: vi.fn(),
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
  fetchOrder: data.fetchOrder,
  fetchPapers: data.fetchPapers,
  addPaper: data.addPaper,
  requestPaper: data.requestPaper,
  assignOrder: data.assignOrder,
  fetchInsurance: data.fetchInsurance,
  fetchMedical: data.fetchMedical,
  fetchPaperHistory: data.fetchPaperHistory,
}));
vi.mock("../../../../features/orders/orderTypesApi", async (original) => ({
  ...(await original<typeof import("../../../../features/orders/orderTypesApi")>()),
  fetchRxDrafts: data.fetchRxDrafts,
  addRxDraft: data.addRxDraft,
  printRxDraft: data.printRxDraft,
  openPrescribing: data.openPrescribing,
}));
vi.mock("../../../../features/contacts/api", async (original) => ({
  ...(await original<typeof import("../../../../features/contacts/api")>()),
  fetchContact: data.fetchContact,
}));
vi.mock("../../../../features/coverage/api", async (original) => ({
  ...(await original<typeof import("../../../../features/coverage/api")>()),
  fetchAuthorizations: data.fetchAuthorizations,
  fetchAuthorization: data.fetchAuthorization,
  saveAuthorization: data.saveAuthorization,
  saveAuthLines: data.saveAuthLines,
  linkAuthorizationOrder: data.linkAuthorizationOrder,
  fetchPolicies: data.fetchPolicies,
}));
vi.mock("../../../../features/directory/api", async (original) => ({
  ...(await original<typeof import("../../../../features/directory/api")>()),
  fetchPeople: data.fetchDirectoryPeople,
  fetchPersonPlaces: data.fetchPersonPlaces,
}));
vi.mock("../../../../features/messaging/api", async (original) => ({
  ...(await original<typeof import("../../../../features/messaging/api")>()),
  fetchMessages: data.fetchMessages,
}));
vi.mock("../../../../features/documents/api", async (original) => ({
  ...(await original<typeof import("../../../../features/documents/api")>()),
  fetchDocuments: vi.fn().mockResolvedValue({ rows: [], total: 0 }),
}));
vi.mock("../../../../features/workqueue/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workqueue/api")>()),
  fetchNotes: vi.fn().mockResolvedValue({ rows: [], total: 0 }),
}));
vi.mock("../../../../features/workspace/api", () => ({
  fetchPeople: vi.fn().mockResolvedValue({ members: [{ user_id: "u2", full_name: "Robin Worker", email: "robin@example.test" }], invitations: [] }),
  fetchBranches: vi.fn().mockResolvedValue([]),
  fetchPersonAccess: vi.fn().mockRejectedValue(new Error("no")),
}));
vi.mock("../../../../features/intake/api", () => ({ fetchLists: vi.fn().mockResolvedValue({ groups: [], lists: [] }) }));

import { ApiError } from "../../../../lib/api";
import { showClassic } from "../shared/testing";
import { CmnBucketPage } from "./CmnBucketPage";
import { CmnRxPage } from "./CmnRxPage";
import { ParBucketPage } from "./ParBucketPage";
import { ParPage } from "./ParPage";

const order = {
  id: "o1",
  contact_id: "c1",
  number: "1001",
  status: "open",
  order_type: "CP",
  branch_id: null,
  order_date: "2026-11-30",
  needed_date: "2026-12-10",
  prescriber_name: "Dr. Example",
  prescriber_npi: "1234567890",
  external_id: "",
  items: [{ id: "i1", code: "E0601", quantity: 1, charge_cents: 0, authorization_required: false, price_type: "", modifiers: [] }],
  created_at: "2026-11-30T15:00:00Z",
  status_changed_at: null,
  created_by: null,
  assignee_id: null,
};
const contact = { id: "c1", first_name: "Pat", last_name: "Exampleson", middle_name: "", dob: "1950-01-02", phone: "", mobile: "", email: "" };
const doctor = { id: "d1", first_name: "Dana", last_name: "Sample", credential: "MD", npi: "1234567890", phone: "5555550100", fax: "5555550199", email: "dana@example.test" };
const place = { id: "pl1", name: "Example Sleep Clinic", npi: "1098765432", phone: "5555550111", fax: "5555550122", city: "Springfield", state: "IL" };
const paper = {
  id: "abcd1234-0000",
  order_id: "o1",
  item_id: null,
  kind: "CMN",
  state: "needed",
  purpose: "initial",
  requested_from: null,
  requested_how: null,
  requested_at: null,
  reask_count: 0,
  signed_on: null,
  valid_until: null,
};
const auth = {
  id: "a1",
  case_id: null,
  order_id: "o1",
  kind: "first",
  payer_id: "p1",
  payer_name: "Example Health",
  channel: "portal",
  status: "pending",
  linked_to: null,
  reference: "",
  number: "PAR-9",
  submitted_at: null,
  decided_on: "",
  starts: "",
  ends: "",
  units: null,
  appeal_by: "",
  assignee_id: null,
  services: "",
  authorized_by: "Sam at the plan",
};

function directory() {
  data.fetchDirectoryPeople.mockResolvedValue({ rows: [doctor], total: 1 });
  data.fetchPersonPlaces.mockResolvedValue([{ link: { person_id: "d1", place_id: "pl1", main: true }, place }]);
}

afterEach(() => vi.clearAllMocks());

describe("Rx/CMN", () => {
  it("lists the paperwork of open orders", async () => {
    data.fetchOrders.mockImplementation(async (_tenant: string, search: { status?: string }) =>
      search.status === "open" ? { rows: [order], total: 1 } : { rows: [], total: 0 },
    );
    data.fetchPapers.mockResolvedValue([paper]);
    data.fetchContact.mockResolvedValue(contact);
    directory();
    showClassic(<CmnBucketPage />);
    expect(await screen.findByText("Certificate of medical necessity")).toBeTruthy();
    expect(await screen.findByText("Exampleson, Pat")).toBeTruthy();
    expect(await screen.findByText("Dana Sample, MD")).toBeTruthy();
  }, 30_000);

  it("asks the directory's doctor for the paper by fax", async () => {
    data.fetchOrders.mockImplementation(async (_tenant: string, search: { status?: string }) =>
      search.status === "open" ? { rows: [order], total: 1 } : { rows: [], total: 0 },
    );
    data.fetchPapers.mockResolvedValue([paper]);
    data.fetchContact.mockResolvedValue(contact);
    data.requestPaper.mockResolvedValue({ ...paper, state: "requested" });
    directory();
    showClassic(<CmnBucketPage />);
    await screen.findByText("Dana Sample, MD");
    fireEvent.click(await screen.findByRole("button", { name: /Send request for/ }));
    expect((screen.getByLabelText(/Doctor Fax/) as HTMLInputElement).value).toContain("555");
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(data.requestPaper).toHaveBeenCalledWith("t1", "o1", "abcd1234-0000", "fax", "d1"));
  }, 30_000);

  it("sends the request for every needed Rx/CMN at once", async () => {
    data.fetchOrders.mockImplementation(async (_tenant: string, search: { status?: string }) =>
      search.status === "open" ? { rows: [order], total: 1 } : { rows: [], total: 0 },
    );
    data.fetchPapers.mockResolvedValue([paper]);
    data.fetchContact.mockResolvedValue(contact);
    data.requestPaper.mockResolvedValue({ ...paper, state: "requested" });
    directory();
    showClassic(<CmnBucketPage />);
    await screen.findByText("Dana Sample, MD");
    fireEvent.click(screen.getByRole("button", { name: "Bulk Action" }));
    expect(await screen.findByText("1 Rx/CMN will be requested.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Send Request" }));
    await waitFor(() => expect(data.requestPaper).toHaveBeenCalledWith("t1", "o1", "abcd1234-0000", "fax", "d1"));
  }, 30_000);

  it("shows the requests and messages in the communication log", async () => {
    data.fetchOrders.mockImplementation(async (_tenant: string, search: { status?: string }) =>
      search.status === "open" ? { rows: [order], total: 1 } : { rows: [], total: 0 },
    );
    data.fetchPapers.mockResolvedValue([{ ...paper, state: "requested", requested_how: "fax", requested_at: "2026-12-01T15:00:00Z" }]);
    data.fetchContact.mockResolvedValue(contact);
    data.fetchPaperHistory.mockResolvedValue([{ action: "requested", from_state: "needed", to_state: "requested", at: "2026-12-01T15:00:00Z", by_user: "u2", by_module: "", note: "" }]);
    data.fetchMessages.mockResolvedValue({
      rows: [{ id: "m1", channel: "fax", status: "delivered", created_at: "2026-12-01T16:00:00Z", sent_at: "2026-12-01T16:00:00Z", template_key: "doctor_request", purpose: "care", sent_by: null, module: "intake" }],
      total: 1,
    });
    directory();
    showClassic(<CmnBucketPage />);
    fireEvent.click(await screen.findByRole("button", { name: /Communication of/ }, { timeout: 10_000 }));
    expect(await screen.findByText("Delivered", undefined, { timeout: 10_000 })).toBeTruthy();
    expect(screen.getByText("Robin Worker")).toBeTruthy();
    expect(data.fetchMessages).toHaveBeenCalledWith("t1", expect.objectContaining({ record_type: "order", record_id: "o1" }));
  }, 30_000);

  it("adds an e-prescription with its draft and prints it for signing", async () => {
    data.fetchOrders.mockResolvedValue({ rows: [order], total: 1 });
    data.fetchRxDrafts.mockResolvedValue([]);
    data.fetchContact.mockResolvedValue(contact);
    data.fetchInsurance.mockResolvedValue({ self_pay: false, policies: [{ rank_label: "Primary", payer_name: "Example Health" }], options: [], completions: [] });
    data.addPaper.mockResolvedValue({ ...paper, kind: "RX" });
    data.addRxDraft.mockResolvedValue({ id: "rx1" });
    data.printRxDraft.mockResolvedValue({ id: "rx1" });
    data.assignOrder.mockResolvedValue(order);
    showClassic(<CmnRxPage />);
    fireEvent.click(await screen.findByRole("button", { name: /Add e-Prescription/ }));
    const select = await screen.findByLabelText(/Draft Orders/);
    await screen.findByRole("option", { name: /1001/ });
    fireEvent.change(select, { target: { value: "o1" } });
    await waitFor(() => expect((screen.getByLabelText("Insurance") as HTMLInputElement).value).toBe("Primary: Example Health"));
    fireEvent.change(screen.getByLabelText("Assign To"), { target: { value: "u2" } });
    fireEvent.change(screen.getByLabelText(/Length of Need/), { target: { value: "99" } });
    fireEvent.change(screen.getByLabelText(/Diagnosis ICD-10/), { target: { value: "g47.33" } });
    fireEvent.change(screen.getByLabelText("Equipment Settings"), { target: { value: "CPAP 10 cm" } });
    fireEvent.change(screen.getByLabelText("E-Signature"), { target: { value: "print" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(data.printRxDraft).toHaveBeenCalledWith("t1", "rx1"));
    expect(data.addPaper).toHaveBeenCalledWith("t1", "o1", "RX", null, "initial");
    expect(data.assignOrder).toHaveBeenCalledWith("t1", "o1", "u2");
    expect(data.addRxDraft).toHaveBeenCalledWith(
      "t1",
      "c1",
      "o1",
      { lines: [{ item: "E0601", directions: "", quantity: "1", refills: 0 }], diagnoses: ["G47.33"], settings: "CPAP 10 cm", length_of_need_months: 99, notes: "" },
      "Dr. Example",
      "1234567890",
    );
  }, 30_000);

  it("lists the open drafts and shows the e-prescribing service's own answer", async () => {
    data.fetchOrders.mockResolvedValue({ rows: [order], total: 1 });
    data.fetchContact.mockResolvedValue(contact);
    data.fetchRxDrafts.mockResolvedValue([
      { id: "rx1abcdef", contact_id: "c1", order_id: "o1", status: "draft", body: { lines: [{ item: "E0601" }] }, document_id: null, handed_at: null },
      { id: "rx2", contact_id: "c1", order_id: "o1", status: "prescribed", body: { lines: [{ item: "A7030" }] }, document_id: null, handed_at: null },
    ]);
    data.openPrescribing.mockRejectedValue(new ApiError(503, "eprescribing_not_set_up", "e-prescribing is not set up for your organization"));
    showClassic(<CmnRxPage />);
    expect(await screen.findByText("RX1ABCDE", undefined, { timeout: 10_000 })).toBeTruthy();
    expect(screen.queryByText("A7030")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /for e-signature/ }));
    expect(await screen.findByText(/not set up for your organization/, undefined, { timeout: 10_000 })).toBeTruthy();
  }, 30_000);
});

describe("PAR", () => {
  it("lists the prior authorizations", async () => {
    data.fetchAuthorizations.mockResolvedValue({ rows: [auth], total: 1 });
    data.fetchOrder.mockResolvedValue(order);
    data.fetchContact.mockResolvedValue(contact);
    data.fetchPolicies.mockResolvedValue({ rows: [], total: 0 });
    showClassic(<ParBucketPage />);
    expect(await screen.findByText("PAR-9")).toBeTruthy();
    expect(screen.getByText("Example Health")).toBeTruthy();
  }, 30_000);

  it("saves the PAR number, details and products", async () => {
    data.fetchAuthorization.mockResolvedValue({ authorization: auth, denial_reason: "", asked_for: "", comments: "", lines: [], log: [], warnings: [], orders: [] });
    data.fetchOrder.mockResolvedValue(order);
    data.fetchOrders.mockResolvedValue({ rows: [order], total: 1 });
    data.fetchContact.mockResolvedValue(contact);
    data.fetchMedical.mockResolvedValue({ lines: [{ item_id: "i1", diagnoses: ["G47.33"], notes: "" }], necessity: "" });
    data.saveAuthorization.mockResolvedValue({});
    data.saveAuthLines.mockResolvedValue({});
    directory();
    showClassic(<ParPage />, { at: "/pars/a1", path: "/pars/:authorizationId" });
    const number = await screen.findByLabelText(/PAR No/);
    expect(await screen.findByText("Example Sleep Clinic")).toBeTruthy();
    expect(await screen.findByText("G47.33")).toBeTruthy();
    fireEvent.change(number, { target: { value: "PAR-10" } });
    await screen.findByRole("option", { name: "Robin Worker" });
    fireEvent.change(screen.getByLabelText("Assign To"), { target: { value: "u2" } });
    fireEvent.change(screen.getByLabelText("Services"), { target: { value: "CPAP" } });
    fireEvent.change(screen.getByLabelText("Comments"), { target: { value: "Call Monday" } });
    fireEvent.click(screen.getByRole("button", { name: /Add Product/ }));
    fireEvent.change(screen.getByLabelText("HCPCS"), { target: { value: "e0601" } });
    fireEvent.change(screen.getByLabelText("Units Approved"), { target: { value: "1" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(data.saveAuthorization).toHaveBeenCalledWith(
        "t1",
        "a1",
        expect.objectContaining({ number: "PAR-10", assignee_id: "u2", services: "CPAP", authorized_by: "Sam at the plan", comments: "Call Monday" }),
      ),
    );
    expect(data.saveAuthLines).toHaveBeenCalledWith("t1", "a1", [{ hcpcs: "E0601", units_approved: 1 }]);
  }, 30_000);

  it("joins the PAR to another order of the patient", async () => {
    const other = { ...order, id: "o2", number: "1002" };
    data.fetchAuthorization.mockResolvedValue({ authorization: auth, denial_reason: "", asked_for: "", comments: "", lines: [], log: [], warnings: [], orders: [] });
    data.fetchOrder.mockResolvedValue(order);
    data.fetchOrders.mockResolvedValue({ rows: [order, other], total: 2 });
    data.fetchContact.mockResolvedValue(contact);
    data.fetchMedical.mockRejectedValue(new Error("no"));
    data.linkAuthorizationOrder.mockResolvedValue({});
    directory();
    showClassic(<ParPage />, { at: "/pars/a1", path: "/pars/:authorizationId" });
    fireEvent.click(await screen.findByRole("tab", { name: "Associated PAR" }));
    const join = await screen.findByLabelText("Join Order");
    await screen.findByRole("option", { name: /1002/ });
    expect(screen.queryByRole("option", { name: /1001 -/ })).toBeNull();
    fireEvent.change(join, { target: { value: "o2" } });
    fireEvent.click(screen.getByRole("button", { name: "Join" }));
    await waitFor(() => expect(data.linkAuthorizationOrder).toHaveBeenCalledWith("t1", "a1", "o2"));
  }, 30_000);
});
