import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

const ops = vi.hoisted(() => ({
  getPreferencesApiV1MePreferencesGet: vi.fn(),
  savePreferencesApiV1MePreferencesPut: vi.fn(),
  listComplianceDevicesApiV1TenantsTenantIdComplianceDevicesGet: vi.fn(),
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet: vi.fn(),
  addWorkNoteApiV1TenantsTenantIdWorkqueueNotesPost: vi.fn(),
  closeWorkNoteApiV1TenantsTenantIdWorkqueueNotesNoteIdClosePost: vi.fn(),
}));
const api = vi.hoisted(() => ({
  fetchDevice: vi.fn(),
  fetchUsage: vi.fn(),
  fetchWindows: vi.fn(),
  fetchDeviceHistory: vi.fn(),
  evaluate: vi.fn(),
  addUsage: vi.fn(),
  endMonitoring: vi.fn(),
  fetchSettings: vi.fn(),
  saveSettings: vi.fn(),
  fetchDeviceFacts: vi.fn(),
  fetchComplianceFilters: vi.fn(),
  markLongTerm: vi.fn(),
  fetchMakerReport: vi.fn(),
  fetchTherapy: vi.fn(),
  fetchReports: vi.fn(),
  fetchChecks: vi.fn(),
  fetchMakers: vi.fn(),
  fetchContact: vi.fn(),
  fetchContacts: vi.fn(),
  fetchOrder: vi.fn(),
  pickupOrder: vi.fn(),
  fetchPersonAccess: vi.fn(),
  fetchPeople: vi.fn(),
  fetchBranches: vi.fn(),
  fetchNotes: vi.fn(),
  fetchMessages: vi.fn(),
  fetchAppointments: vi.fn(),
  fetchResources: vi.fn(),
}));

vi.mock("@connect/api-contracts", async (original) => ({ ...(await original<typeof import("@connect/api-contracts")>()), ...ops }));
vi.mock("../../../../app/session", () => ({
  useSession: () => ({
    session: {
      user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
      tenants: [{ id: "t1", name: "Example Medical", role: "owner", lifecycle_status: "active" }],
    },
    signOut: vi.fn(),
  }),
}));
vi.mock("../../../../features/compliance/api", async (original) => ({
  ...(await original<typeof import("../../../../features/compliance/api")>()),
  fetchDevice: api.fetchDevice,
  fetchUsage: api.fetchUsage,
  fetchWindows: api.fetchWindows,
  fetchDeviceHistory: api.fetchDeviceHistory,
  evaluate: api.evaluate,
  addUsage: api.addUsage,
  endMonitoring: api.endMonitoring,
  fetchSettings: api.fetchSettings,
  saveSettings: api.saveSettings,
  fetchDeviceFacts: api.fetchDeviceFacts,
  fetchComplianceFilters: api.fetchComplianceFilters,
  markLongTerm: api.markLongTerm,
  fetchMakerReport: api.fetchMakerReport,
  fetchTherapy: api.fetchTherapy,
  fetchReports: api.fetchReports,
  fetchChecks: api.fetchChecks,
  fetchMakers: api.fetchMakers,
}));
vi.mock("../../../../features/contacts/api", async (original) => ({
  ...(await original<typeof import("../../../../features/contacts/api")>()),
  fetchContact: api.fetchContact,
  fetchContacts: api.fetchContacts,
}));
vi.mock("../../../../features/orders/api", async (original) => ({
  ...(await original<typeof import("../../../../features/orders/api")>()),
  fetchOrder: api.fetchOrder,
  pickupOrder: api.pickupOrder,
}));
vi.mock("../../../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workspace/api")>()),
  fetchPersonAccess: api.fetchPersonAccess,
  fetchPeople: api.fetchPeople,
  fetchBranches: api.fetchBranches,
}));
vi.mock("../../../../features/workqueue/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workqueue/api")>()),
  fetchNotes: api.fetchNotes,
}));
vi.mock("../../../../features/messaging/api", async (original) => ({
  ...(await original<typeof import("../../../../features/messaging/api")>()),
  fetchMessages: api.fetchMessages,
}));
vi.mock("../../../../features/scheduling/api", async (original) => ({
  ...(await original<typeof import("../../../../features/scheduling/api")>()),
  fetchAppointments: api.fetchAppointments,
  fetchResources: api.fetchResources,
}));

import { ApiError } from "../../../../lib/api";
import { classicRoute } from "../../../routes";

const DEVICE = {
  id: "d1",
  contact_id: "c1",
  order_id: "o1",
  item_code: "E0601",
  branch_id: "b1",
  setup_on: "2026-11-20",
  status: "monitoring",
  status_reason: "",
  has_serial: true,
  connected: false,
  fetched_through: null,
  met_on: null,
  created_at: "2026-11-20T10:00:00Z",
  updated_at: "2026-11-20T10:00:00Z",
  source: "person",
};

const CONTACT = { id: "c1", first_name: "Robin", last_name: "Patient", middle_name: "", dob: "1960-04-02", phone: "", mobile: "5555550100", work_phone: "", email: "" };
const ORDER = {
  id: "o1",
  contact_id: "c1",
  number: "1001",
  status: "completed",
  order_type: "CPAP",
  branch_id: "b1",
  needed_date: "",
  prescriber_name: "Dr. Example",
  prescriber_npi: "1234567890",
  external_id: "",
  assignee_id: null,
  created_by: "u1",
  created_at: "2026-11-19T10:00:00Z",
  items: [{ id: "i1", code: "E0601", quantity: 1 }],
};

const FACTS = {
  device_id: "d1",
  prescriber_name: "Dr. Example",
  prescriber_npi: "1234567890",
  primary_payer_id: "p1",
  primary_payer: "Example Health",
  secondary_payer: "",
  plan_type: "PPO",
  technician_id: null,
  technician: "Sam Driver",
  schedule_start: null,
  schedule_end: null,
  warehouse_id: null,
  last_note: "Called the patient",
  last_note_at: "2026-11-25T10:00:00Z",
  percent: 80,
  usage_days: 12,
  referral_source: "Sample Referral Clinic",
  facility: "Sample Care Home",
  marketing_rep_id: null,
  stat: "Yes",
};

function ready() {
  ops.getPreferencesApiV1MePreferencesGet.mockResolvedValue({
    preferences: [{ key: "ui", chosen: "classic", organization_default: null, effective: "classic" }],
    can_set_defaults: true,
  });
  ops.listComplianceDevicesApiV1TenantsTenantIdComplianceDevicesGet.mockResolvedValue({ devices: [DEVICE], total: 3 });
  ops.getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet.mockResolvedValue({
    lists: [{ owner: "workqueue", key: "note_type", label: "Note type", group: "", editable: true, origin: "", note: "", changed: false, options: [{ code: "GEN", label: "General" }] }],
  });
  ops.addWorkNoteApiV1TenantsTenantIdWorkqueueNotesPost.mockResolvedValue({ id: "n9" });
  api.fetchDevice.mockResolvedValue(DEVICE);
  api.fetchUsage.mockResolvedValue([{ day: "2026-11-21", minutes: 300, source: "person", received_at: "2026-11-22T10:00:00Z" }]);
  api.fetchWindows.mockResolvedValue([]);
  api.fetchDeviceHistory.mockResolvedValue([]);
  api.evaluate.mockResolvedValue(DEVICE);
  api.addUsage.mockResolvedValue(DEVICE);
  api.endMonitoring.mockResolvedValue({ ...DEVICE, status: "ended" });
  api.fetchSettings.mockResolvedValue({ coaching: false, alerts: true, connected: false });
  api.saveSettings.mockResolvedValue({ coaching: true, alerts: true, connected: false });
  api.fetchDeviceFacts.mockResolvedValue([FACTS]);
  api.fetchComplianceFilters.mockResolvedValue({
    doctors: [{ value: "1234567890", label: "Dr. Example", count: 2 }],
    branches: [{ value: "b1", label: "b1", count: 3 }],
    payers: [],
    makers: [],
    technicians: [],
    plan_types: [],
  });
  api.markLongTerm.mockResolvedValue({ ...DEVICE, status: "met", long_term_since: "2026-12-01" });
  api.fetchMakerReport.mockResolvedValue({});
  api.fetchTherapy.mockResolvedValue([]);
  api.fetchReports.mockResolvedValue([]);
  api.fetchChecks.mockResolvedValue([]);
  api.fetchMakers.mockResolvedValue([]);
  api.fetchContact.mockResolvedValue(CONTACT);
  api.fetchContacts.mockResolvedValue({ rows: [CONTACT], total: 1 });
  api.fetchOrder.mockResolvedValue(ORDER);
  api.pickupOrder.mockResolvedValue({ ...ORDER, id: "o2", number: "1002" });
  api.fetchPersonAccess.mockRejectedValue(new ApiError(403, "permission_denied", "no"));
  api.fetchPeople.mockResolvedValue({ members: [{ user_id: "u1", email: "avery@example.test", full_name: "Avery Example", role: "owner", role_label: "Owner", is_you: true }], invitations: [] });
  api.fetchBranches.mockResolvedValue([{ id: "b1", name: "Main Branch" }]);
  api.fetchNotes.mockResolvedValue({
    rows: [
      { id: "n1", record_type: "contact", record_id: "c1", kind: "GEN", reason: "", severity: "", text: "Called the patient", state: "open", pinned: false, assigned_to: "u1", needed_by: "", created_by: "u1", created_at: "2026-11-25T10:00:00Z", updated_at: null, closed_at: null, closed_by: null, source: "person" },
    ],
    total: 1,
  });
  api.fetchMessages.mockResolvedValue({ rows: [], total: 0 });
  api.fetchAppointments.mockResolvedValue({ rows: [], total: 0 });
  api.fetchResources.mockResolvedValue({ rows: [], total: 0 });
}

function show(path: string) {
  const router = createMemoryRouter([classicRoute(), { path: "/app/*", element: <p>New look</p> }], { initialEntries: [path] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

const wait = { timeout: 10_000 };

beforeAll(async () => {
  await import("../../../shell/ClassicLayout");
  await import("./ComplianceDashboard");
  await import("./ComplianceList");
  await import("./CompliancePatientSearch");
  await import("./PatientCompliance");
}, 60_000);

afterEach(() => vi.clearAllMocks());

describe("classic compliance", { timeout: 60_000 }, () => {
  it("shows the dashboard buckets with counts, the issue buckets and the filter panel", async () => {
    ready();
    const router = show("/classic/complianceDashboard");
    expect(await screen.findByRole("heading", { level: 1, name: "Compliance Dashboard" }, wait)).toBeTruthy();
    expect(await screen.findByLabelText("Compliant: 3", undefined, wait)).toBeTruthy();
    expect(await screen.findByLabelText("No Data: 3", undefined, wait)).toBeTruthy();
    const issue = ops.listComplianceDevicesApiV1TenantsTenantIdComplianceDevicesGet.mock.calls.find(([, params]) => params.issue === "no_data");
    expect(issue?.[1]).toMatchObject({ issue: "no_data", limit: 1 });
    const call = ops.listComplianceDevicesApiV1TenantsTenantIdComplianceDevicesGet.mock.calls.find(([, params]) => params.status?.[0] === "met");
    expect(call?.[1]).toMatchObject({ status: ["met"], limit: 1 });
    // A day bucket counts the devices still in their trial by days since setup.
    const day = ops.listComplianceDevicesApiV1TenantsTenantIdComplianceDevicesGet.mock.calls.find(([, params]) => params.setup_from);
    expect(day?.[1]).toMatchObject({ status: ["monitoring", "at_risk"] });
    fireEvent.click(screen.getByRole("button", { name: "Filter" }));
    const panel = screen.getByRole("complementary", { name: "Filter" });
    fireEvent.click(await within(panel).findByLabelText(/Dr\. Example \(2\)/, undefined, wait));
    fireEvent.click(within(panel).getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(router.state.location.search).toContain("prescriber_npi=1234567890"));
  });

  it("marks a compliant patient as long term from the report", async () => {
    ready();
    api.fetchDevice.mockResolvedValue({ ...DEVICE, status: "met", met_on: "2026-11-30", long_term_since: null });
    show("/classic/complianceDashboard/patientComplianceDashboard/CMPL/d1/report");
    fireEvent.click(await screen.findByRole("button", { name: "Mark as Long Term" }, wait));
    await waitFor(() => expect(api.markLongTerm).toHaveBeenCalledWith("t1", "d1"));
  });

  it("saves the compliance settings from the dashboard", async () => {
    ready();
    show("/classic/complianceDashboard");
    fireEvent.click(await screen.findByRole("button", { name: "Settings" }, wait));
    const dialog = await screen.findByRole("dialog", { name: "Compliance Settings" });
    fireEvent.click(await within(dialog).findByLabelText(/Send coaching messages/));
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.saveSettings).toHaveBeenCalledWith("t1", { coaching: true, alerts: true }));
  });

  it("loads a bucket's grid with the patient and order", async () => {
    ready();
    show("/classic/complianceDashboard/complianceList/CMPL");
    expect(await screen.findByRole("heading", { level: 1, name: "Compliant" }, wait)).toBeTruthy();
    const grid = await screen.findByRole("table", { name: "Compliant compliance list" }, wait);
    expect(await within(grid).findByText("Robin Patient", undefined, wait)).toBeTruthy();
    expect(await within(grid).findByText("1001")).toBeTruthy();
    expect(within(grid).getByText("Dr. Example")).toBeTruthy();
    expect(await within(grid).findByText("Example Health", undefined, wait)).toBeTruthy();
    expect(api.fetchDeviceFacts).toHaveBeenCalledWith("t1", ["d1"]);
    // The order's details, from the device facts, in columns chosen from the grid settings.
    fireEvent.click(screen.getByRole("button", { name: "Grid Settings" }));
    const settings = screen.getByRole("dialog", { name: "Grid Settings" });
    for (const column of ["Facility", "Referral Source", "STAT"]) fireEvent.click(within(settings).getByRole("checkbox", { name: column }));
    expect(within(settings).getByRole("checkbox", { name: "Marketing Rep" })).toBeTruthy();
    expect(await within(grid).findByText("Sample Care Home")).toBeTruthy();
    expect(within(grid).getByText("Sample Referral Clinic")).toBeTruthy();
    expect(within(grid).getByText("Yes")).toBeTruthy();
  });

  it("opens a patient's report, evaluates and saves typed usage", async () => {
    ready();
    show("/classic/complianceDashboard/patientComplianceDashboard/2DC/d1/report");
    expect(await screen.findByRole("region", { name: "Patient Robin Patient" }, wait)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Report" }).getAttribute("aria-current")).toBe("page");
    const list = screen.getByRole("region", { name: "List" });
    expect(await within(list).findByText("Robin Patient", undefined, wait)).toBeTruthy();

    fireEvent.click(await screen.findByRole("button", { name: "Evaluate Now" }));
    await waitFor(() => expect(api.evaluate).toHaveBeenCalledWith("t1", "d1"));

    fireEvent.click(screen.getByRole("button", { name: "Add Usage" }));
    const dialog = await screen.findByRole("dialog", { name: "Add Usage" });
    fireEvent.change(within(dialog).getByLabelText(/Usage Date/), { target: { value: "2026-11-25" } });
    fireEvent.change(within(dialog).getByLabelText(/Minutes/), { target: { value: "320" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.addUsage).toHaveBeenCalledWith("t1", "d1", [{ day: "2026-11-25", minutes: 320 }]));
  });

  it("deactivates the patient with a reason", async () => {
    ready();
    show("/classic/complianceDashboard/devices/d1/report");
    fireEvent.click(await screen.findByRole("button", { name: "Deactivate PT" }, wait));
    fireEvent.click(await screen.findByRole("button", { name: "Yes" }));
    const dialog = await screen.findByRole("dialog", { name: "Deactivate PT" });
    fireEvent.change(within(dialog).getByLabelText(/Notes/), { target: { value: "Returned the device" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.endMonitoring).toHaveBeenCalledWith("t1", "d1", "Returned the device"));
  });

  it("lists the patient's notes and adds one", async () => {
    ready();
    const router = show("/classic/complianceDashboard/devices/d1/internalNotes");
    expect(await screen.findByText("Called the patient", undefined, wait)).toBeTruthy();
    expect(screen.getByText("Open Notes")).toBeTruthy();
    fireEvent.click(screen.getByRole("link", { name: "Add Notes" }));
    const form = await screen.findByRole("form", { name: "Add Notes" });
    fireEvent.change(within(form).getByLabelText(/Note Description/), { target: { value: "Left a voicemail" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(ops.addWorkNoteApiV1TenantsTenantIdWorkqueueNotesPost).toHaveBeenCalledWith(
        "t1",
        expect.objectContaining({ record_type: "contact", record_id: "c1", text: "Left a voicemail" }),
      ),
    );
    await waitFor(() => expect(router.state.location.pathname).toBe("/classic/complianceDashboard/devices/d1/internalNotes"));
  });

  it("searches All Patient by name", async () => {
    ready();
    show("/classic/complianceDashboard/patientSearch");
    expect(await screen.findByRole("heading", { level: 1, name: "All Patient" }, wait)).toBeTruthy();
    expect(screen.getByText(/No data found/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Last Name"), { target: { value: "Patient" } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    const grid = await screen.findByRole("table", { name: "Compliance patients" }, wait);
    expect(await within(grid).findByText("Robin Patient", undefined, wait)).toBeTruthy();
    expect(api.fetchContacts).toHaveBeenCalledWith("t1", expect.objectContaining({ q: "Patient" }));
    expect(ops.listComplianceDevicesApiV1TenantsTenantIdComplianceDevicesGet).toHaveBeenCalledWith("t1", expect.objectContaining({ contact_id: "c1" }));
  });
});
