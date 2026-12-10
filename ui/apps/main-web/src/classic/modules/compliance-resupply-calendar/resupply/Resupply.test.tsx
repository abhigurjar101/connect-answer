import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchSummary: vi.fn(),
  fetchCycles: vi.fn(),
  fetchCycle: vi.fn(),
  fetchCycleQuestions: vi.fn(),
  confirmCycle: vi.fn(),
  cancelCycle: vi.fn(),
  declineCycle: vi.fn(),
  notNowCycle: vi.fn(),
  saveCycleDetail: vi.fn(),
  addCycleItem: vi.fn(),
  fetchPrograms: vi.fn(),
  fetchEnrolment: vi.fn(),
  fetchDue: vi.fn(),
  fetchEnrolmentHistory: vi.fn(),
  moveEnrolment: vi.fn(),
  setNextDate: vi.fn(),
}));
const other = vi.hoisted(() => ({
  fetchContact: vi.fn(),
  saveContact: vi.fn(),
  fetchPolicies: vi.fn(),
  fetchPersonAccess: vi.fn(),
  fetchPeople: vi.fn(),
  fetchBranches: vi.fn(),
  fetchReferenceLists: vi.fn(),
  fetchNotes: vi.fn(),
  fetchOrder: vi.fn(),
  fetchOrders: vi.fn(),
  fetchDocuments: vi.fn(),
  uploadDocument: vi.fn(),
  saveDocument: vi.fn(),
  addResupplyNote: vi.fn(),
  fetchEligibility: vi.fn(),
  fetchItems: vi.fn(),
  fetchDirectoryPeople: vi.fn(),
  fetchPlaces: vi.fn(),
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
vi.mock("../../../../features/resupply/api", async (original) => ({
  ...(await original<typeof import("../../../../features/resupply/api")>()),
  ...api,
}));
vi.mock("../../../../features/contacts/api", async (original) => ({
  ...(await original<typeof import("../../../../features/contacts/api")>()),
  fetchContact: other.fetchContact,
  saveContact: other.saveContact,
}));
vi.mock("../../../../features/coverage/api", async (original) => ({
  ...(await original<typeof import("../../../../features/coverage/api")>()),
  fetchPolicies: other.fetchPolicies,
  fetchEligibility: other.fetchEligibility,
}));
vi.mock("../../../../features/inventory/api", async (original) => ({
  ...(await original<typeof import("../../../../features/inventory/api")>()),
  fetchItems: other.fetchItems,
}));
vi.mock("../../../../features/directory/api", async (original) => ({
  ...(await original<typeof import("../../../../features/directory/api")>()),
  fetchPeople: other.fetchDirectoryPeople,
  fetchPlaces: other.fetchPlaces,
}));
vi.mock("../../../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workspace/api")>()),
  fetchPersonAccess: other.fetchPersonAccess,
  fetchPeople: other.fetchPeople,
  fetchBranches: other.fetchBranches,
}));
vi.mock("../../../../features/records/lists", async (original) => ({
  ...(await original<typeof import("../../../../features/records/lists")>()),
  fetchReferenceLists: other.fetchReferenceLists,
}));
vi.mock("../../../../features/workqueue/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workqueue/api")>()),
  fetchNotes: other.fetchNotes,
}));
vi.mock("../../../../features/orders/api", async (original) => ({
  ...(await original<typeof import("../../../../features/orders/api")>()),
  fetchOrder: other.fetchOrder,
  fetchOrders: other.fetchOrders,
}));
vi.mock("../../../../features/documents/api", async (original) => ({
  ...(await original<typeof import("../../../../features/documents/api")>()),
  fetchDocuments: other.fetchDocuments,
  uploadDocument: other.uploadDocument,
  saveDocument: other.saveDocument,
}));
vi.mock("./notesApi", async (original) => ({
  ...(await original<typeof import("./notesApi")>()),
  addResupplyNote: other.addResupplyNote,
}));

import { WorkspaceProvider } from "../../../../app/WorkspaceContext";
import { ApiError } from "../../../../lib/api";
import { ClassicToastProvider, ConfirmProvider } from "../../../components";
import { EnrolmentPage } from "./EnrolmentPage";
import { resupplyPages } from "./pages";
import { PatientManagement } from "./PatientManagement";
import { ResupplyBucketList } from "./ResupplyBucketList";
import { ResupplyDashboard } from "./ResupplyDashboard";

const contact = {
  id: "c1",
  first_name: "Pat",
  last_name: "Example",
  middle_name: "",
  title: "",
  suffix: "",
  dob: "1950-02-03",
  gender: "F",
  marital_status: "",
  language: "",
  contact_methods: [],
  phone: "",
  mobile: "5550100100",
  work_phone: "",
  email: "",
  address: "1 Main St",
  address2: "",
  city: "Springfield",
  state: "IL",
  zip: "62701",
  county: "",
  time_zone: "",
  addresses: [],
  status: "active",
  do_not_contact: false,
  active: true,
  source: "person",
  label: "CA-1001",
  created_at: "",
  created_by: null,
  updated_at: "",
  updated_by: null,
};

const cycle = {
  id: "cy100000-0000",
  enrolment_id: "en1",
  program_id: "p1",
  contact_id: "c1",
  branch_id: null,
  status: "asking",
  due_on: "2026-11-30",
  items: [
    { code: "A7030", label: "Full face mask", eligible_on: "2026-11-30", due_on: "2026-11-30", quantity: 1, max_quantity: 1, confirmed_quantity: null },
    { code: "A7038", label: "Filter", eligible_on: "2026-11-30", due_on: "2026-11-30", quantity: 2, max_quantity: 6, confirmed_quantity: null },
  ],
  attempts: 2,
  last_attempt_at: null,
  escalated_at: null,
  confirmed_at: null,
  confirmed_by: null,
  confirmed_by_user: null,
  address_changed: false,
  insurance_changed: false,
  order_id: null,
  next_on: null,
  outcome_reason: "",
  created_at: "2026-11-20T10:00:00Z",
  updated_at: "",
  source: "module",
  confirmed_reference: "",
  owner_id: null,
  assignee_id: "u1",
  order_detail: { stat: false, billing_on: null, prescriber_id: null, prescriber_name: "", prescriber_npi: "", rendering_id: null, facility_id: null, marketing_id: null, secondary_marketing_id: null, place_of_service: "", diagnoses: [], patient_resp: "", network: "", network_label: "", lines: [], self_pay: false },
};

const program = { id: "p1", name: "CPAP supplies", items: [], order_type: "Resupply", active: true };

function show(at: string, path: string, element: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <div className="ca-classic">
        <ClassicToastProvider>
          <ConfirmProvider>
            <WorkspaceProvider fallback={<p>No organization</p>}>
              <MemoryRouter initialEntries={[at]}>
                <Routes>
                  <Route path={path} element={element} />
                  <Route path="*" element={<p>Somewhere else</p>} />
                </Routes>
              </MemoryRouter>
            </WorkspaceProvider>
          </ConfirmProvider>
        </ClassicToastProvider>
      </div>
    </QueryClientProvider>,
  );
}

const MANAGEMENT = "/classic/resupply/resupplyPtientManagement/:contactId/:cycleId/*";

beforeEach(() => {
  // Days Outstanding and the due windows count from today.
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(new Date("2026-12-03T12:00:00"));
  other.fetchPersonAccess.mockRejectedValue(new ApiError(403, "permission_denied", "no"));
  other.fetchPeople.mockResolvedValue({ members: [{ user_id: "u1", full_name: "Avery Example", email: "avery@example.test" }], invitations: [] });
  other.fetchBranches.mockResolvedValue([]);
  other.fetchReferenceLists.mockResolvedValue([]);
  other.fetchContact.mockResolvedValue(contact);
  other.fetchPolicies.mockResolvedValue({ rows: [{ id: "po1", level: "primary", payer_name: "Medicare", active: true, in_force: true, ends: "", starts: "2026-01-01", member_id: "1EG4", group_number: "" }], total: 1 });
  other.fetchNotes.mockResolvedValue({ rows: [], total: 0 });
  other.fetchOrders.mockResolvedValue({ rows: [], total: 0 });
  other.fetchEligibility.mockResolvedValue({ rows: [{ id: "el1", status: "active" }], total: 1 });
  other.fetchItems.mockResolvedValue({
    rows: [
      { id: "i1", code: "FF-MED", name: "Full face mask, medium", billing_code: "A7030", manufacturer: "Invented Medical", active: true },
      { id: "i2", code: "HG-1", name: "Headgear", billing_code: "A7035", manufacturer: "Invented Medical", active: true },
    ],
    total: 2,
  });
  other.fetchDirectoryPeople.mockResolvedValue({ rows: [{ id: "d1", first_name: "Ada", last_name: "Lane", credential: "MD", npi: "1003000126" }], total: 1 });
  other.fetchPlaces.mockResolvedValue({ rows: [{ id: "f1", name: "Invented Sleep Lab" }], total: 1 });
  api.saveCycleDetail.mockImplementation((_tenant: string, _id: string, input: Record<string, unknown>) => Promise.resolve({ ...cycle, ...input }));
  api.fetchPrograms.mockResolvedValue({ rows: [program], total: 1 });
  api.fetchCycle.mockResolvedValue(cycle);
  api.fetchCycles.mockResolvedValue({ rows: [cycle], total: 1 });
  api.fetchCycleQuestions.mockResolvedValue({
    question_sets: [{ id: "qs1", name: "Mask", codes: [], payer_id: "", questions: [{ key: "fit", text: "Does the mask still fit?", kind: "yes_no", required: true }], active: true, created_at: "", updated_at: "" }],
    answers: [],
    next: null,
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe("classic resupply", { timeout: 60_000 }, () => {
  it("registers a real page for every resupply path", () => {
    for (const page of resupplyPages) {
      expect(page.path.startsWith("/classic/resupply")).toBe(true);
      expect(page.lazy).toBeTypeOf("function");
    }
    const paths = resupplyPages.map((page) => page.path);
    expect(paths).toContain("/classic/resupply/buckets");
    expect(paths).toContain("/classic/resupply/resupplyPtientManagement");
    expect(paths).toContain("/classic/resupply/enrolments/:enrolmentId");
    expect(paths).toContain("/classic/resupply/resupplyPtientManagement/:contactId/:cycleId/resupplyNotes");
  });

  it("shows the dashboard buckets with their counts", async () => {
    api.fetchSummary.mockResolvedValue({ cycles: { asking: 4, open: 1 }, enrolments: { active: 9 }, due_week: 2, due_month: 5, waiting_order: 0, review: 0 });
    show("/classic/resupply", "/classic/resupply", <ResupplyDashboard />);
    expect(await screen.findByLabelText("Contact Patient: 4")).toBeTruthy();
    expect(screen.getByLabelText("Due This Week: 2")).toBeTruthy();
    expect(screen.getByRole("link", { name: /New Order/ }).getAttribute("href")).toBe("/classic/resupply/buckets/open");
  });

  it("loads a bucket's grid from the cycles of that status", async () => {
    show("/classic/resupply/buckets/asking", "/classic/resupply/buckets/:bucketTypeCd", <ResupplyBucketList />);
    const link = await screen.findByRole("link", { name: "Example, Pat" });
    expect(link.getAttribute("href")).toBe("/classic/dashboard/user/patientManagement/c1");
    expect(screen.getByRole("link", { name: "CY100000" }).getAttribute("href")).toBe(
      "/classic/resupply/resupplyPtientManagement/c1/cy100000-0000/contactPatient",
    );
    expect(api.fetchCycles).toHaveBeenCalledWith("t1", expect.objectContaining({ status: "asking", offset: 0 }));
    // Due 11/30, today 12/03: three days outstanding.
    const row = link.closest("tr")!;
    expect(within(row).getByText("3")).toBeTruthy();
  });

  it("fills the bucket grid's patient columns from coverage, orders and the cycle", async () => {
    other.fetchOrders.mockResolvedValue({ rows: [{ id: "o1", order_date: "2026-09-01", created_at: "2026-09-01T10:00:00Z", prescriber_name: "Dr Ada Lane", items: [] }], total: 1 });
    show("/classic/resupply/buckets/asking", "/classic/resupply/buckets/:bucketTypeCd", <ResupplyBucketList />);
    const row = (await screen.findByRole("link", { name: "Example, Pat" })).closest("tr")!;
    expect(await within(row).findByText("Medicare")).toBeTruthy();
    expect(within(row).getByText("Active")).toBeTruthy();
    expect(within(row).getByText("09/01/2026")).toBeTruthy();
    expect(within(row).getByText("Dr Ada Lane")).toBeTruthy();
    expect(within(row).getByText("Avery Example")).toBeTruthy();
    expect(within(row).getByText("CA-1001")).toBeTruthy();
    expect(screen.queryByText("Coming soon")).toBeNull();
  });

  it("records the patient's answer: questions, products, then Workflow Status", async () => {
    api.confirmCycle.mockResolvedValue({ ...cycle, status: "ordered" });
    show("/classic/resupply/resupplyPtientManagement/c1/cy100000-0000/contactPatient", MANAGEMENT, <PatientManagement />);
    expect(await screen.findByText("Example, Pat")).toBeTruthy();
    expect(screen.getByText("Medicare")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("I spoke with the patient"));
    const answers = await screen.findByRole("group", { name: "Does the mask still fit?" });
    fireEvent.click(within(answers).getByLabelText("Yes"));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    const filters = await screen.findByLabelText("Qty A7038");
    fireEvent.change(filters, { target: { value: "4" } });
    fireEvent.change(screen.getByLabelText("Charge A7038"), { target: { value: "12.50" } });
    fireEvent.click(screen.getByLabelText("Self Pay A7038"));
    fireEvent.click(screen.getByRole("button", { name: "Delete A7030" }));
    fireEvent.click(screen.getByRole("button", { name: "Finish" }));
    const dialog = await screen.findByRole("dialog", { name: "Workflow Status" });
    fireEvent.change(within(dialog).getByLabelText("Order Owner"), { target: { value: "u1" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.saveCycleDetail).toHaveBeenCalledWith(
        "t1",
        "cy100000-0000",
        expect.objectContaining({
          owner_id: "u1",
          assignee_id: "u1",
          lines: [expect.objectContaining({ code: "A7038", charge_cents: 1250, self_pay: true })],
        }),
      ),
    );
    await waitFor(() =>
      expect(api.confirmCycle).toHaveBeenCalledWith(
        "t1",
        "cy100000-0000",
        expect.objectContaining({
          items: [{ code: "A7038", quantity: 4 }],
          answers: [{ question_set_id: "qs1", key: "fit", answer: "yes" }],
          reference: "Phone call to (555) 010-0100",
        }),
      ),
    );
    expect(await screen.findByText("Saved Successfully.")).toBeTruthy();
  });

  it("adds a product from the organization's products", async () => {
    api.addCycleItem.mockResolvedValue(cycle);
    show("/classic/resupply/resupplyPtientManagement/c1/cy100000-0000/contactPatient/editFlg", MANAGEMENT, <PatientManagement />);
    expect((await screen.findAllByText("CA-1001")).length).toBeGreaterThan(0);
    expect((await screen.findByLabelText("Manufacturer A7030") as HTMLInputElement).value).toBe("Invented Medical");
    fireEvent.click(screen.getByRole("button", { name: "Add Product" }));
    const dialog = await screen.findByRole("dialog", { name: "Add Product" });
    const product = within(dialog).getByLabelText(/Product/) as HTMLSelectElement;
    await waitFor(() => expect(product.options.length).toBe(2));
    fireEvent.change(product, { target: { value: "i2" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(api.addCycleItem).toHaveBeenCalledWith("t1", "cy100000-0000", { code: "A7035", label: "HG-1", quantity: 1 }));
  });

  it("saves a call result note when the patient was not reached", async () => {
    other.addResupplyNote.mockResolvedValue({ id: "n1" });
    show("/classic/resupply/resupplyPtientManagement/c1/cy100000-0000/contactPatient", MANAGEMENT, <PatientManagement />);
    fireEvent.click(await screen.findByLabelText("Left Message"));
    expect((screen.getByLabelText(/Note Description/) as HTMLTextAreaElement).value).toBe("Called on: (555) 010-0100, Left Message.");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(other.addResupplyNote).toHaveBeenCalledWith(
        "t1",
        expect.objectContaining({ cycleId: "cy100000-0000", subject: "Left Message Notes", kind: "CPN", status: "C", assignedTo: "u1" }),
      ),
    );
  });

  it("saves the patient's information from Edit Detail", async () => {
    other.saveContact.mockResolvedValue(contact);
    show("/classic/resupply/resupplyPtientManagement/c1/cy100000-0000/editDetail", MANAGEMENT, <PatientManagement />);
    const first = await screen.findByLabelText(/First Name:/);
    fireEvent.change(first, { target: { value: "Patricia" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(other.saveContact).toHaveBeenCalledWith("t1", "c1", expect.objectContaining({ first_name: "Patricia", last_name: "Example", zip: "62701" })),
    );
  });

  it("saves the order fields from Edit Detail to the cycle", async () => {
    other.saveContact.mockResolvedValue(contact);
    show("/classic/resupply/resupplyPtientManagement/c1/cy100000-0000/editDetail", MANAGEMENT, <PatientManagement />);
    await screen.findByLabelText(/First Name:/);
    expect(screen.queryByText("Coming soon")).toBeNull();
    fireEvent.change(screen.getByLabelText("STAT"), { target: { value: "yes" } });
    fireEvent.change(screen.getByLabelText("Patient Resp"), { target: { value: "20%" } });
    const doctor = screen.getByLabelText("Ordering Doctor") as HTMLSelectElement;
    await waitFor(() => expect(doctor.options.length).toBe(2));
    fireEvent.change(doctor, { target: { value: "d1" } });
    fireEvent.change(screen.getByLabelText("Facility"), { target: { value: "f1" } });
    fireEvent.change(screen.getByLabelText("1"), { target: { value: "g47.33" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.saveCycleDetail).toHaveBeenCalledWith(
        "t1",
        "cy100000-0000",
        expect.objectContaining({
          stat: true,
          patient_resp: "20%",
          prescriber_id: "d1",
          prescriber_name: "Ada Lane, MD",
          prescriber_npi: "1003000126",
          facility_id: "f1",
          diagnoses: ["G47.33"],
          assignee_id: "u1",
        }),
      ),
    );
  });

  it("keeps a note on an uploaded document and shows its category", async () => {
    other.fetchDocuments.mockResolvedValue({ rows: [{ id: "doc1", kind: "OT", title: "Invented page", note: "Signed copy", created_by: null, source: "person", received_at: "", size_bytes: 10, owner_type: "resupply_cycle", owner_id: "cy100000-0000" }], total: 1 });
    show("/classic/resupply/resupplyPtientManagement/c1/cy100000-0000/resupplyDocuments", MANAGEMENT, <PatientManagement />);
    expect(await screen.findByText("Signed copy")).toBeTruthy();
    expect(screen.getByText("OD")).toBeTruthy();
    expect(screen.queryByText("Coming soon")).toBeNull();
  });

  it("pauses an enrolment with a reason", async () => {
    api.fetchEnrolment.mockResolvedValue({ id: "en1", program_id: "p1", contact_id: "c1", order_id: null, branch_id: null, status: "active", status_reason: "", started_on: "2026-01-01", next_due_on: "2026-12-30", items: [], created_at: "", updated_at: "", source: "" });
    api.fetchDue.mockResolvedValue({ today: "2026-12-03", policy_in_force: true, held: "", items: [{ code: "A7030", label: "Full face mask", last_delivered: "2026-09-01", every_days: 90, eligible_on: "2026-11-30", due_on: "2026-11-30", quantity: 1, max_quantity: 1, payer_rule: false }] });
    api.fetchEnrolmentHistory.mockResolvedValue([]);
    api.moveEnrolment.mockResolvedValue({});
    show("/classic/resupply/enrolments/en1", "/classic/resupply/enrolments/:enrolmentId", <EnrolmentPage />);
    expect(await screen.findByText("Full face mask")).toBeTruthy();
    expect(await screen.findByText("Example, Pat")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    const dialog = await screen.findByRole("dialog", { name: "Pause Enrolment" });
    fireEvent.change(within(dialog).getByLabelText(/Reason/), { target: { value: "In hospital" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.moveEnrolment).toHaveBeenCalledWith("t1", "en1", "pause", "In hospital"));
  });
});
