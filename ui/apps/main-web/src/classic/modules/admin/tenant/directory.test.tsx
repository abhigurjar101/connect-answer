import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const dir = vi.hoisted(() => ({
  fetchPeople: vi.fn(),
  fetchPerson: vi.fn(),
  addPerson: vi.fn(),
  savePerson: vi.fn(),
  fetchPersonPlaces: vi.fn(),
  fetchPlaces: vi.fn(),
  fetchPlace: vi.fn(),
  savePlace: vi.fn(),
  saveLink: vi.fn(),
  removeLink: vi.fn(),
  searchRegistry: vi.fn(),
  addFromRegistry: vi.fn(),
  fetchGroups: vi.fn(),
  fetchGroupPlaces: vi.fn(),
  addGroup: vi.fn(),
  fetchPlaceGroups: vi.fn(),
  fetchPlacePeople: vi.fn(),
  addGroupPlace: vi.fn(),
  removeGroupPlace: vi.fn(),
  fetchExclusions: vi.fn(),
  checkExclusions: vi.fn(),
  reviewExclusion: vi.fn(),
}));
const pro = vi.hoisted(() => ({ fetchProMembers: vi.fn(), addProMember: vi.fn(), inviteProMember: vi.fn() }));
const lists = vi.hoisted(() => ({ fetchReferenceLists: vi.fn() }));
const people = vi.hoisted(() => ({ activeMembers: vi.fn() }));

vi.mock("../../../../app/session", () => ({
  useSession: () => ({
    session: {
      user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
      tenants: [{ id: "t1", name: "Example Medical", role: "owner", lifecycle_status: "active" }],
    },
    signOut: vi.fn(),
  }),
}));
vi.mock("../../../../features/directory/api", async (original) => ({
  ...(await original<typeof import("../../../../features/directory/api")>()),
  ...dir,
}));
vi.mock("../../../../features/portal/proApi", async (original) => ({
  ...(await original<typeof import("../../../../features/portal/proApi")>()),
  ...pro,
}));
vi.mock("../../../../features/records/lists", async (original) => ({
  ...(await original<typeof import("../../../../features/records/lists")>()),
  ...lists,
}));
vi.mock("../../../../features/workspace/people", async (original) => ({
  ...(await original<typeof import("../../../../features/workspace/people")>()),
  ...people,
}));

import { NO_PERSON_DETAILS, NO_PLACE_DETAILS } from "../../../../features/directory/api";
import { showAdmin } from "../testing";
import { DoctorEditPage } from "./DoctorEditPage";
import { DoctorPage } from "./DoctorPage";
import { FacilityEditPage } from "./FacilityEditPage";
import { FacilityPage } from "./FacilityPage";

const BASE = "/classic/admin/adminDashboard";

vi.setConfig({ testTimeout: 30_000 });

const doctor = {
  id: "p1",
  first_name: "Ana",
  last_name: "Ruiz",
  credential: "",
  npi: "1999999999",
  specialty: "",
  phone: "",
  fax: "",
  email: "ana@example.test",
  line1: "",
  line2: "",
  city: "Austin",
  state: "TX",
  zip: "",
  practice_name: "Ruiz Clinic",
  notes: "",
  active: true,
  source: "person",
  contact_preference: "",
  medicaid_id: "",
  medicaid_state: "",
  working_hours: [],
  rep_user_id: "u2",
  pecos_enrolled: null,
  pecos_checked_at: null,
  details: { ...NO_PERSON_DETAILS, middle_name: "Q" },
  legacy_id: "D-77",
  label: "Ana Ruiz (NPI 1999999999)",
  created_at: "",
  created_by: null,
  updated_at: "",
  updated_by: null,
};
const center = {
  id: "f1",
  name: "Sample Sleep Center",
  kind: "",
  npi: "",
  phone: "",
  fax: "",
  line1: "",
  line2: "",
  city: "Austin",
  state: "TX",
  zip: "",
  notes: "",
  active: true,
  source: "person",
  contact_preference: "",
  email: "",
  medicaid_id: "",
  medicaid_state: "",
  working_hours: [],
  rep_user_id: null,
  details: { ...NO_PLACE_DETAILS, location_id: "L-7" },
  legacy_id: null,
  label: "Sample Sleep Center",
  created_at: "",
  created_by: null,
  updated_at: "",
  updated_by: null,
};
const north = { id: "g1", name: "North system", notes: "", active: true, place_count: 1, created_at: "", created_by: null, updated_at: "", updated_by: null, details: { code: "N1", phone: "5550100500", fax: "", email: "" } };

beforeEach(() => {
  lists.fetchReferenceLists.mockResolvedValue([
    { owner: "directory", key: "doctor_prefix", label: "Prefix", group: "", editable: true, origin: "", note: "", changed: false, options: [{ code: "DR", label: "Dr.", active: true }] },
    { owner: "directory", key: "facility_sales_stage", label: "Sales stage", group: "", editable: true, origin: "", note: "", changed: false, options: [{ code: "QUALIFIED", label: "Qualified", active: true }] },
  ]);
  people.activeMembers.mockResolvedValue([{ user_id: "u2", email: "rep@example.test", full_name: "Rae Rep", role: "member", role_label: "Member", is_you: false }]);
  pro.fetchProMembers.mockResolvedValue({ members: [], total: 0, organizations_index: false });
  dir.fetchPlaces.mockResolvedValue({ rows: [center], total: 1 });
  dir.fetchPersonPlaces.mockResolvedValue([]);
  dir.fetchGroups.mockResolvedValue([north]);
  dir.fetchGroupPlaces.mockResolvedValue([center]);
  dir.fetchPlaceGroups.mockResolvedValue([]);
  dir.fetchPlacePeople.mockResolvedValue([]);
  dir.saveLink.mockResolvedValue({});
  dir.fetchExclusions.mockResolvedValue({ configured: true, latest: null, history: [] });
});
afterEach(() => vi.clearAllMocks());

describe("Doctor / Provider", () => {
  it("lists the doctors with the marketing rep's name", async () => {
    dir.fetchPeople.mockResolvedValue({ rows: [doctor], total: 1 });
    showAdmin(<DoctorPage />, { path: `${BASE}/doctor` });
    expect(await screen.findByText("Ruiz Clinic")).toBeTruthy();
    expect(await screen.findByText("Rae Rep")).toBeTruthy();
    expect(dir.fetchPeople).toHaveBeenCalledWith("t1", expect.objectContaining({ limit: 50, offset: 0 }));
    expect(screen.queryByText("Coming soon")).toBeNull();
  });

  it("searches the NPI registry and adds a doctor from a result", async () => {
    dir.fetchPeople.mockResolvedValue({ rows: [], total: 0 });
    dir.searchRegistry.mockResolvedValue({
      ready: true,
      results: [{ npi: "1234567893", kind: "person", active: true, name: "Lee Park", first_name: "Lee", last_name: "Park", credential: "MD", organization: "", line1: "", line2: "", city: "Austin", state: "TX", zip: "", phone: "", fax: "", taxonomy: "Sleep", person_id: null, place_id: null }],
    });
    dir.addFromRegistry.mockResolvedValue({ kind: "person", created: true, person: { ...doctor, id: "p9" }, place: null });
    const { router } = showAdmin(<DoctorPage />, { path: `${BASE}/doctor` });
    fireEvent.click(screen.getByRole("button", { name: "NPI Registry Search" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/^Last Name/), { target: { value: "Park" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Search" }));
    await waitFor(() => expect(dir.searchRegistry).toHaveBeenCalledWith("t1", expect.objectContaining({ last_name: "Park", kind: "person" })));
    fireEvent.click(await within(dialog).findByRole("button", { name: "Add" }));
    await waitFor(() => expect(dir.addFromRegistry).toHaveBeenCalledWith("t1", "1234567893"));
    await waitFor(() => expect(router.state.location.pathname).toBe(`${BASE}/doctor/p9`));
  });

  it("says when the NPI registry is not set up", async () => {
    dir.fetchPeople.mockResolvedValue({ rows: [], total: 0 });
    dir.searchRegistry.mockResolvedValue({ ready: false, results: [] });
    showAdmin(<DoctorPage />, { path: `${BASE}/doctor` });
    fireEvent.click(screen.getByRole("button", { name: "NPI Registry Search" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/^NPI Number/), { target: { value: "1234567893" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Search" }));
    expect(await within(dialog).findByText(/not set up/)).toBeTruthy();
  });

  it("saves a new doctor with its details and primary facility", async () => {
    dir.addPerson.mockResolvedValue({ ...doctor, id: "p2" });
    showAdmin(<DoctorEditPage />, { path: `${BASE}/doctor/:personId`, at: `${BASE}/doctor/new` });
    fireEvent.change(screen.getByLabelText(/^First Name/), { target: { value: "Lee" } });
    fireEvent.change(screen.getByLabelText(/^Last Name/), { target: { value: "Park" } });
    fireEvent.change(screen.getByLabelText(/^Mobile/), { target: { value: "5550100400" } });
    await screen.findByRole("option", { name: "Dr." });
    fireEvent.change(screen.getByLabelText(/^Prefix/), { target: { value: "DR" } });
    await screen.findAllByRole("option", { name: "Sample Sleep Center" });
    fireEvent.change(screen.getByLabelText(/^Primary Facility/), { target: { value: "f1" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(dir.addPerson).toHaveBeenCalledWith(
        "t1",
        expect.objectContaining({ first_name: "Lee", last_name: "Park", details: expect.objectContaining({ prefix: "DR", mobile: "5550100400" }) }),
      ),
    );
    await waitFor(() => expect(dir.saveLink).toHaveBeenCalledWith("t1", { person_id: "p2", place_id: "f1", main: true, note: "" }));
  });

  it("shows the legacy id and sends the doctor portal link", async () => {
    dir.fetchPerson.mockResolvedValue(doctor);
    pro.addProMember.mockResolvedValue({ id: "m1" });
    pro.inviteProMember.mockResolvedValue({});
    showAdmin(<DoctorEditPage />, { path: `${BASE}/doctor/:personId`, at: `${BASE}/doctor/p1` });
    expect(((await screen.findByLabelText(/^Legacy ID/)) as HTMLInputElement).value).toBe("D-77");
    expect((screen.getByLabelText(/^Middle Name/) as HTMLInputElement).value).toBe("Q");
    fireEvent.click(screen.getByRole("button", { name: "Send Doctor Portal Link" }));
    await waitFor(() => expect(pro.addProMember).toHaveBeenCalledWith("t1", expect.objectContaining({ kind: "doctor", directory_id: "p1", email: "ana@example.test" })));
    await waitFor(() => expect(pro.inviteProMember).toHaveBeenCalledWith("t1", "m1", "email"));
  });
});

describe("Doctor exclusion screening", () => {
  const possible = {
    id: "x1",
    person_id: "p1",
    source: "oig_leie",
    source_label: "OIG exclusion list (LEIE)",
    outcome: "possible_match",
    needs_review: true,
    reason: "Same NPI on the list.",
    matches: [{ last_name: "Ruiz", first_name: "Ana", organization: "", npi: "1999999999", specialty: "", state: "TX", exclusion_type: "1128a1", excluded_on: "2020-03-19", reinstated_on: "", matched_by: "npi" }],
    list_date: "2026-12-01",
    checked_at: "2026-12-06T15:00:00Z",
    checked_by: "u1",
    review_item_id: "w1",
    reviews_check_id: null,
  };

  it("checks the doctor and a person reviews a possible match with a note", async () => {
    dir.fetchPerson.mockResolvedValue(doctor);
    dir.checkExclusions.mockResolvedValue({ configured: true, latest: possible, history: [possible] });
    const cleared = { ...possible, id: "x2", outcome: "cleared", needs_review: false, reason: "Different state.", matches: [], reviews_check_id: "x1" };
    dir.reviewExclusion.mockResolvedValue({ configured: true, latest: cleared, history: [cleared, possible] });
    showAdmin(<DoctorEditPage />, { path: `${BASE}/doctor/:personId`, at: `${BASE}/doctor/p1` });
    const card = await screen.findByRole("region", { name: "Exclusion Lists" });
    expect(await within(card).findByText(/Never screened/)).toBeTruthy();
    fireEvent.click(within(card).getByRole("button", { name: "Check exclusions" }));
    expect(await within(card).findByText("Possible match, needs review")).toBeTruthy();
    expect(within(card).getByText(/matched by NPI/)).toBeTruthy();
    fireEvent.click(within(card).getByRole("button", { name: "Save review" }));
    expect(within(card).getByText(/Say why/)).toBeTruthy();
    fireEvent.change(within(card).getByLabelText("Note"), { target: { value: "Different state." } });
    fireEvent.click(within(card).getByRole("button", { name: "Save review" }));
    await waitFor(() => expect(dir.reviewExclusion).toHaveBeenCalledWith("t1", "x1", "cleared", "Different state."));
    expect(await within(card).findByText("Cleared by review")).toBeTruthy();
    expect(within(card).getByText("Earlier checks (1)")).toBeTruthy();
  });

  it("is not shown for a new doctor", async () => {
    showAdmin(<DoctorEditPage />, { path: `${BASE}/doctor/:personId`, at: `${BASE}/doctor/new` });
    await screen.findByLabelText(/^First Name/);
    expect(screen.queryByRole("region", { name: "Exclusion Lists" })).toBeNull();
    expect(dir.fetchExclusions).not.toHaveBeenCalled();
  });
});

describe("Facility Group", () => {
  it("lists the groups with their code and adds one", async () => {
    dir.addGroup.mockResolvedValue({ ...north, id: "g2" });
    showAdmin(<FacilityPage />, { path: `${BASE}/facility` });
    expect(await screen.findByText("N1")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add Facility Group" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/^Facility Group Name/), { target: { value: "South" } });
    fireEvent.change(within(dialog).getByLabelText(/^Facility Group Code/), { target: { value: "S1" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(dir.addGroup).toHaveBeenCalledWith("t1", { name: "South", notes: "", details: { code: "S1", phone: "", fax: "", email: "" } }),
    );
  });

  it("shows each facility's group on the facility tab", async () => {
    showAdmin(<FacilityPage />, { path: `${BASE}/facility` });
    fireEvent.click(screen.getByRole("tab", { name: "Facility" }));
    expect(await screen.findByText("Sample Sleep Center")).toBeTruthy();
    expect(await screen.findByText("North system")).toBeTruthy();
  });

  it("saves a facility's details and puts it in a group", async () => {
    dir.fetchPlace.mockResolvedValue(center);
    dir.savePlace.mockResolvedValue(center);
    dir.addGroupPlace.mockResolvedValue({ places: [] });
    showAdmin(<FacilityEditPage />, { path: `${BASE}/facility/:placeId`, at: `${BASE}/facility/f1` });
    expect(((await screen.findByLabelText(/^Location ID/)) as HTMLInputElement).value).toBe("L-7");
    fireEvent.change(screen.getByLabelText(/^Commercial #/), { target: { value: "C-1" } });
    await screen.findByRole("option", { name: "North system" });
    fireEvent.change(screen.getByLabelText(/^Facility Group Name/), { target: { value: "g1" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(dir.savePlace).toHaveBeenCalledWith("t1", "f1", expect.objectContaining({ details: expect.objectContaining({ commercial_no: "C-1", location_id: "L-7" }) })));
    await waitFor(() => expect(dir.addGroupPlace).toHaveBeenCalledWith("t1", "g1", "f1"));
  });

  it("saves the CRM tab", async () => {
    dir.fetchPlace.mockResolvedValue(center);
    dir.savePlace.mockResolvedValue(center);
    showAdmin(<FacilityEditPage />, { path: `${BASE}/facility/:placeId`, at: `${BASE}/facility/f1` });
    fireEvent.click(await screen.findByRole("tab", { name: "CRM" }));
    fireEvent.change(await screen.findByLabelText(/^Probability/), { target: { value: "60" } });
    await screen.findByRole("option", { name: "Qualified" });
    fireEvent.change(screen.getByLabelText(/^Sales Stage/), { target: { value: "QUALIFIED" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(dir.savePlace).toHaveBeenCalledWith("t1", "f1", expect.objectContaining({ details: expect.objectContaining({ crm_probability: 60, sales_stage: "QUALIFIED" }) })),
    );
  });
});
