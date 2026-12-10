import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchFacilities: vi.fn(),
  fetchLists: vi.fn(),
  fetchContacts: vi.fn(),
  addContact: vi.fn(),
  saveContact: vi.fn(),
  uploadDocument: vi.fn(),
  saveProfile: vi.fn(),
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
vi.mock("../../../../features/intake/api", async (original) => ({
  ...(await original<typeof import("../../../../features/intake/api")>()),
  fetchFacilities: api.fetchFacilities,
  fetchLists: api.fetchLists,
}));
vi.mock("../../../../features/contacts/api", async (original) => ({
  ...(await original<typeof import("../../../../features/contacts/api")>()),
  fetchContacts: api.fetchContacts,
  addContact: api.addContact,
  saveContact: api.saveContact,
  saveProfile: api.saveProfile,
}));
vi.mock("../../../../features/orders/orderTypesApi", async (original) => ({
  ...(await original<typeof import("../../../../features/orders/orderTypesApi")>()),
  fetchQuestionSets: vi.fn().mockResolvedValue([]),
}));
vi.mock("../../../../features/documents/api", async (original) => ({ ...(await original<typeof import("../../../../features/documents/api")>()), uploadDocument: api.uploadDocument }));

import { showClassic } from "../shared/testing";
import { PatientRegistrationPage } from "./PatientRegistrationPage";

const facility = { emergency_services: true, price_cents: 25000, id: "f1", name: "Example Imaging", kind: "Imaging", npi: "", phone: "5550100100", fax: "", line1: "1 Main St", line2: "", city: "Springfield", state: "IL", zip: "62701", notes: "", active: true, source: "manual", label: "", created_at: "", created_by: null, updated_at: "", updated_by: null };

afterEach(() => vi.clearAllMocks());

describe("Patient Registration", () => {
  it("finds a location, registers the patient and completes", async () => {
    api.fetchFacilities.mockResolvedValue({ facilities: [facility], total: 1 });
    api.fetchLists.mockResolvedValue({ groups: [], lists: [] });
    api.addContact.mockResolvedValue({ contact: { id: "p9", first_name: "Pat", last_name: "Exampleson", dob: "1950-02-03", mobile: "", email: "" }, duplicates: [] });
    showClassic(<PatientRegistrationPage />);

    fireEvent.change(screen.getByLabelText("Facility"), { target: { value: "Example" } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("Example Imaging", undefined, { timeout: 10_000 })).toBeTruthy();
    expect(screen.getByText("Yes")).toBeTruthy();
    expect(screen.getByText("$250.00")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Select" }));

    expect(await screen.findByText(/You have selected/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("First Name is required.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/First Name/), { target: { value: "Pat" } });
    fireEvent.change(screen.getByLabelText(/Last Name/), { target: { value: "Exampleson" } });
    fireEvent.change(screen.getByLabelText(/Date of Birth/), { target: { value: "1950-02-03" } });
    fireEvent.change(screen.getByLabelText("Member ID"), { target: { value: "M-100" } });
    fireEvent.change(screen.getByLabelText("Weight (LBS)"), { target: { value: "165" } });
    fireEvent.change(screen.getByLabelText("Availability Notes / Scheduling Instructions"), { target: { value: "Mornings only" } });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(api.addContact).toHaveBeenCalled());
    expect(api.addContact.mock.calls[0]![1]).toMatchObject({ first_name: "Pat", last_name: "Exampleson", dob: "1950-02-03" });
    await waitFor(() => expect(api.saveProfile).toHaveBeenCalled());
    expect(api.saveProfile.mock.calls[0]![1]).toBe("p9");
    expect(api.saveProfile.mock.calls[0]![2]).toMatchObject({ member_id: "M-100", weight_lbs: 165, extra: { scheduling_notes: "Mornings only" } });

    expect(await screen.findByText("Please upload if available:", undefined, { timeout: 10_000 })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Complete" }));
    expect(await screen.findByText("Seach for convenient locations and pricing with no commitment.")).toBeTruthy();
  }, 30_000);
});
