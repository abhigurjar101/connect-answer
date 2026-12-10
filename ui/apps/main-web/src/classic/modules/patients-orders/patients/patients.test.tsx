import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const data = vi.hoisted(() => ({
  fetchContacts: vi.fn(),
  fetchContact: vi.fn(),
  addContact: vi.fn(),
  saveContact: vi.fn(),
  setContactActive: vi.fn(),
  fetchProfile: vi.fn(),
  saveProfile: vi.fn(),
  fetchLinks: vi.fn(),
  fetchMerges: vi.fn(),
  fetchOrders: vi.fn(),
  fetchPolicies: vi.fn(),
  fetchAccount: vi.fn(),
  fetchChecks: vi.fn(),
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
vi.mock("../../../../features/contacts/api", async (original) => ({
  ...(await original<typeof import("../../../../features/contacts/api")>()),
  fetchContacts: data.fetchContacts,
  fetchContact: data.fetchContact,
  addContact: data.addContact,
  saveContact: data.saveContact,
  setContactActive: data.setContactActive,
  fetchProfile: data.fetchProfile,
  saveProfile: data.saveProfile,
  fetchLinks: data.fetchLinks,
  fetchMerges: data.fetchMerges,
}));
vi.mock("../../../../features/orders/api", async (original) => ({
  ...(await original<typeof import("../../../../features/orders/api")>()),
  fetchOrders: data.fetchOrders,
}));
vi.mock("../../../../features/coverage/api", async (original) => ({
  ...(await original<typeof import("../../../../features/coverage/api")>()),
  fetchPolicies: data.fetchPolicies,
}));
vi.mock("../../../../features/eligibility/api", async (original) => ({
  ...(await original<typeof import("../../../../features/eligibility/api")>()),
  fetchChecks: data.fetchChecks,
}));
vi.mock("../../../../features/billing/api", async (original) => ({
  ...(await original<typeof import("../../../../features/billing/api")>()),
  fetchAccount: data.fetchAccount,
}));
vi.mock("../../../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workspace/api")>()),
  fetchPeople: vi.fn().mockResolvedValue({ members: [], invitations: [] }),
  fetchBranches: vi.fn().mockResolvedValue([]),
  fetchPersonAccess: vi.fn().mockRejectedValue(new Error("not allowed")),
}));
vi.mock("../../../../features/intake/api", () => ({ fetchLists: vi.fn().mockRejectedValue(new Error("no lists")) }));
vi.mock("../../../../features/portal/api", async (original) => ({
  ...(await original<typeof import("../../../../features/portal/api")>()),
  fetchPortalContact: vi.fn().mockResolvedValue({ enabled: false, links: [], requests: [] }),
}));

import type { Contact } from "../../../../features/contacts/api";
import { showClassic, stamp } from "../shared/testing";
import { bmiOf } from "./tabs/PatientInfoTab";
import { groupOf } from "./tabs/InsuranceTab";
import { usageSummary } from "./tabs/ComplianceTab";
import { matches, EMPTY_FILTERS, PatientSearchPage } from "./PatientSearchPage";
import { PatientAddPage } from "./PatientAddPage";
import { PatientManagementPage } from "./PatientManagementPage";

const pat: Contact = {
  ...stamp,
  id: "c1",
  first_name: "Pat",
  last_name: "Exampleson",
  middle_name: "",
  title: "",
  suffix: "",
  dob: "1950-02-03",
  gender: "F",
  marital_status: "",
  language: "",
  contact_methods: [],
  phone: "",
  mobile: "5550100142",
  work_phone: "",
  email: "pat@example.test",
  address: "1 Example Way",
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
  label: "",
};

beforeEach(() => {
  data.fetchContacts.mockResolvedValue({ rows: [pat], total: 1 });
  data.fetchContact.mockResolvedValue(pat);
  data.fetchOrders.mockResolvedValue({ rows: [], total: 0 });
  data.fetchPolicies.mockResolvedValue({ rows: [], total: 0 });
  data.fetchAccount.mockResolvedValue({ contact_id: "c1", balance_cents: 1250, on_account_cents: 0, open_charges: [], currency: "USD" });
  data.fetchProfile.mockResolvedValue({ contact_id: "c1", weight_lbs: 150, height_ft: 5, height_in: 6, death_date: "", race: "", ethnicity: "", notes: "", updated_at: null, updated_by: null });
  data.fetchLinks.mockResolvedValue([]);
  data.fetchMerges.mockResolvedValue([]);
});

afterEach(() => vi.clearAllMocks());

describe("classic patient search", () => {
  it("searches and lists the patients found as cards", async () => {
    showClassic(<PatientSearchPage />);
    expect(screen.getByText("Search for a patient to see results.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Last Name"), { target: { value: "Exampleson" } });
    fireEvent.click(screen.getByRole("button", { name: /Search/ }));
    expect(await screen.findByRole("link", { name: "Exampleson, Pat" })).toBeTruthy();
    expect(data.fetchContacts).toHaveBeenCalledWith("t1", expect.objectContaining({ q: "Exampleson" }));
    expect(screen.getByText("02/03/1950")).toBeTruthy();
  });

  it("asks for a criteria before searching", () => {
    showClassic(<PatientSearchPage />);
    fireEvent.click(screen.getByRole("button", { name: /Search/ }));
    expect(screen.getByRole("alert").textContent).toContain("Enter at least one search criteria.");
    expect(data.fetchContacts).not.toHaveBeenCalled();
  });

  it("finds patients by their legacy id and shows Eligibility's own notice", async () => {
    const { EligibilityNotice } = await import("../../../../features/eligibility/api");
    data.fetchChecks.mockRejectedValue(new EligibilityNotice("not_connected"));
    showClassic(<PatientSearchPage />);
    fireEvent.change(screen.getByLabelText("Last Name"), { target: { value: "Exampleson" } });
    fireEvent.change(screen.getByLabelText("Patient Legacy Id"), { target: { value: "OLD-42" } });
    fireEvent.click(screen.getByLabelText("Search in Eligibility DB"));
    fireEvent.click(screen.getByRole("button", { name: /Search/ }));
    expect(await screen.findByText(/Eligibility is not connected to a provider yet/)).toBeTruthy();
    expect(data.fetchContacts).toHaveBeenCalledWith("t1", expect.objectContaining({ legacy_ref: "OLD-42" }));
    expect(await screen.findByRole("link", { name: "Exampleson, Pat" })).toBeTruthy();
  });

  it("filters on what the server does not", () => {
    expect(matches(pat, { ...EMPTY_FILTERS, dob: "1950-02-03", city: "spring" })).toBe(true);
    expect(matches(pat, { ...EMPTY_FILTERS, dob: "1950-02-04" })).toBe(false);
    expect(matches(pat, { ...EMPTY_FILTERS, status: "inactive" })).toBe(false);
    expect(matches(pat, { ...EMPTY_FILTERS, phoneNo: "010-0142" })).toBe(true);
  });
});

describe("classic add patient", () => {
  it("checks the required fields, then saves through the API", async () => {
    data.addContact.mockResolvedValue({ contact: { ...pat, id: "c9" }, duplicates: [] });
    showClassic(<PatientAddPage />, { at: "/classic/dashboard/user/patientManagement/new", path: "/classic/dashboard/user/patientManagement/new" });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("First Name is required.")).toBeTruthy();
    expect(data.addContact).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText(/First Name/), { target: { value: "Robin" } });
    fireEvent.change(screen.getByLabelText(/Last Name/), { target: { value: "Sample" } });
    fireEvent.change(screen.getByLabelText(/Date of Birth/), { target: { value: "1960-01-01" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(data.addContact).toHaveBeenCalled());
    expect(data.addContact.mock.calls[0]![1]).toMatchObject({ first_name: "Robin", last_name: "Sample", dob: "1960-01-01" });
    expect(data.addContact.mock.calls[0]![2]).toBe(false);
    expect(data.saveProfile).not.toHaveBeenCalled();
  });

  it("saves the status and the patient details once the patient is added", async () => {
    data.addContact.mockResolvedValue({ contact: { ...pat, id: "c9" }, duplicates: [] });
    data.saveProfile.mockResolvedValue({});
    showClassic(<PatientAddPage />);
    fireEvent.change(screen.getByLabelText(/First Name/), { target: { value: "Robin" } });
    fireEvent.change(screen.getByLabelText(/Last Name/), { target: { value: "Sample" } });
    fireEvent.change(screen.getByLabelText(/Date of Birth/), { target: { value: "1960-01-01" } });
    fireEvent.change(screen.getByLabelText("SSN"), { target: { value: "1234" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("SSN must be 9 digits.")).toBeTruthy();
    expect(data.addContact).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("SSN"), { target: { value: "123-45-6789" } });
    fireEvent.change(screen.getByLabelText("Legacy ID"), { target: { value: "OLD-42" } });
    fireEvent.change(screen.getByLabelText("Status"), { target: { value: "inactive" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(data.saveProfile).toHaveBeenCalled());
    expect(data.setContactActive).toHaveBeenCalledWith("t1", "c9", false);
    expect(data.saveProfile.mock.calls[0]![1]).toBe("c9");
    expect(data.saveProfile.mock.calls[0]![2].extra).toMatchObject({ ssn: "123456789", legacy_ref: "OLD-42" });
  });

  it("shows the likely duplicates and adds anyway on request", async () => {
    data.addContact.mockResolvedValueOnce({ contact: null, duplicates: [pat] }).mockResolvedValueOnce({ contact: { ...pat, id: "c9" }, duplicates: [] });
    showClassic(<PatientAddPage />);
    fireEvent.change(screen.getByLabelText(/First Name/), { target: { value: "Pat" } });
    fireEvent.change(screen.getByLabelText(/Last Name/), { target: { value: "Exampleson" } });
    fireEvent.change(screen.getByLabelText(/Date of Birth/), { target: { value: "1950-02-03" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Existing Patient found with patient name and DOB")).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Add as New Patient" }));
    await waitFor(() => expect(data.addContact).toHaveBeenCalledTimes(2));
    expect(data.addContact.mock.calls[1]![2]).toBe(true);
  });
});

describe("classic patient management", () => {
  const at = "/classic/dashboard/user/patientManagement/c1";
  const path = "/classic/dashboard/user/patientManagement/:contactId";

  it("shows the header and the old tabs in order", async () => {
    showClassic(<PatientManagementPage />, { at, path });
    expect(await screen.findByText("Pat Exampleson", undefined, { timeout: 5000 })).toBeTruthy();
    const tabs = screen.getAllByRole("tab").map((tab) => tab.textContent);
    expect(tabs).toEqual([
      "Patient Information",
      "Insurance Information",
      "Order",
      "Notes",
      "Documents",
      "Equipments",
      "Campaigns",
      "Compliance",
      "Billing",
      "Payment Receipt",
      "Audit",
    ]);
    expect(await screen.findByText("$12.50")).toBeTruthy();
  });

  it("saves the patient information through the API", async () => {
    data.saveContact.mockResolvedValue({ ...pat, email: "new@example.test" });
    showClassic(<PatientManagementPage />, { at, path });
    const section = await screen.findByRole("region", { name: "Patient Information" }, { timeout: 5000 });
    const email = within(section).getByRole("textbox", { name: "Email" });
    fireEvent.change(email, { target: { value: "new@example.test" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(data.saveContact).toHaveBeenCalled());
    expect(data.saveContact.mock.calls[0]![1]).toBe("c1");
    expect(data.saveContact.mock.calls[0]![2]).toMatchObject({ email: "new@example.test", first_name: "Pat" });
    expect(data.setContactActive).not.toHaveBeenCalled();
  });

  it("lists the patient's orders on the Order tab", async () => {
    data.fetchOrders.mockResolvedValue({
      rows: [
        {
          id: "o1",
          contact_id: "c1",
          number: "1001",
          status: "open",
          order_type: "CPAP",
          branch_id: null,
          order_date: "2026-11-01",
          needed_date: "2026-11-05",
          self_pay: false,
          prescriber_name: "Dr. Example",
          prescriber_npi: "",
          external_id: "",
          items: [],
          created_at: "",
          updated_at: "",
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
        },
      ],
      total: 1,
    });
    showClassic(<PatientManagementPage />, { at: `${at}?tab=order`, path });
    expect(await screen.findByRole("link", { name: "1001" }, { timeout: 5000 })).toBeTruthy();
    expect(data.fetchOrders).toHaveBeenCalledWith("t1", expect.objectContaining({ contact_id: "c1" }));
  });
});

describe("helpers", () => {
  it("works out BMI, policy groups and usage", () => {
    expect(bmiOf(5, 6, 150)).toBe("24.2");
    expect(bmiOf(null, 6, 150)).toBe("");
    const base = { active: true, starts: "2026-01-01", ends: "" } as never;
    expect(groupOf(base, "2026-12-03")).toBe("active");
    expect(groupOf({ ...(base as object), starts: "2027-01-01" } as never, "2026-12-03")).toBe("pending");
    expect(groupOf({ ...(base as object), ends: "2026-06-01" } as never, "2026-12-03")).toBe("inactive");
    const usage = usageSummary([{ minutes: 300 }, { minutes: 0 }, { minutes: 120 }], 3);
    expect(usage.usageDays).toBe("2/3");
    expect(usage.fourHours).toBe(1);
  });
});
