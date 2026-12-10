import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const ops = vi.hoisted(() => ({
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet: vi.fn(),
  saveReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyPut: vi.fn(),
  listSchedulingHourExceptionsApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourExceptionsGet: vi.fn(),
  addSchedulingHourExceptionApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourExceptionsPost: vi.fn(),
  removeSchedulingHourExceptionApiV1TenantsTenantIdSchedulingHourExceptionsExceptionIdRemovePost: vi.fn(),
  listSchedulingHolidayRulesApiV1TenantsTenantIdSchedulingHolidayRulesGet: vi.fn(),
  addSchedulingHolidayRuleApiV1TenantsTenantIdSchedulingHolidayRulesPost: vi.fn(),
  generateSchedulingHolidaysApiV1TenantsTenantIdSchedulingHolidayRulesGeneratePost: vi.fn(),
  removeSchedulingHolidayRuleApiV1TenantsTenantIdSchedulingHolidayRulesRuleIdRemovePost: vi.fn(),
}));
const ws = vi.hoisted(() => ({
  fetchPersonAccess: vi.fn(),
  fetchPeople: vi.fn(),
  fetchAccounts: vi.fn(),
  fetchRoles: vi.fn(),
  invitePerson: vi.fn(),
  inviteMany: vi.fn(),
  fetchBranches: vi.fn(),
  addBranch: vi.fn(),
  updateBranch: vi.fn(),
  fetchBranchChoices: vi.fn(),
  addTicketTemplate: vi.fn(),
  setTicketTemplateActive: vi.fn(),
  fetchProfile: vi.fn(),
  saveProfile: vi.fn(),
  fetchStaffProfileChoices: vi.fn(),
  fetchMemberProfile: vi.fn(),
  saveMemberProfile: vi.fn(),
  changeMemberRole: vi.fn(),
  fetchActivity: vi.fn(),
  fetchTeams: vi.fn(),
  addTeam: vi.fn(),
}));
const dir = vi.hoisted(() => ({ fetchPeople: vi.fn(), fetchPlaces: vi.fn(), addPerson: vi.fn() }));
const orders = vi.hoisted(() => ({ fetchCheckSettings: vi.fn(), fetchApprovalTypes: vi.fn(), fetchFormTemplates: vi.fn() }));
const orderTypes = vi.hoisted(() => ({ fetchOrderTypes: vi.fn() }));
const billing = vi.hoisted(() => ({ fetchSchedules: vi.fn() }));
const coverage = vi.hoisted(() => ({ fetchPayers: vi.fn() }));
const inv = vi.hoisted(() => ({
  fetchLocations: vi.fn(),
  saveLocation: vi.fn(),
  fetchServiceAreas: vi.fn(),
  addServiceAreas: vi.fn(),
  saveServiceArea: vi.fn(),
  removeServiceArea: vi.fn(),
}));

vi.mock("@connect/api-contracts", async (original) => ({ ...(await original<object>()), ...ops }));
vi.mock("../../../../app/session", () => ({
  useSession: () => ({
    session: {
      user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
      tenants: [{ id: "t1", name: "Example Medical", role: "owner", lifecycle_status: "active" }],
    },
    signOut: vi.fn(),
  }),
}));
vi.mock("../../../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workspace/api")>()),
  ...ws,
}));
vi.mock("../../../../features/directory/api", async (original) => ({
  ...(await original<typeof import("../../../../features/directory/api")>()),
  ...dir,
}));
vi.mock("../../../../features/orders/api", async (original) => ({
  ...(await original<typeof import("../../../../features/orders/api")>()),
  ...orders,
}));
vi.mock("../../../../features/orders/orderTypesApi", async (original) => ({
  ...(await original<typeof import("../../../../features/orders/orderTypesApi")>()),
  ...orderTypes,
}));
vi.mock("../../../../features/billing/api", async (original) => ({
  ...(await original<typeof import("../../../../features/billing/api")>()),
  ...billing,
}));
vi.mock("../../../../features/coverage/api", async (original) => ({
  ...(await original<typeof import("../../../../features/coverage/api")>()),
  ...coverage,
}));
vi.mock("../../../../features/inventory/api", async (original) => ({
  ...(await original<typeof import("../../../../features/inventory/api")>()),
  ...inv,
}));

import { emptyBranchDetails, emptyStaffProfile } from "../../../../features/workspace/api";
import { ApiError } from "../../../../lib/api";
import { showAdmin } from "../testing";
import { BranchOfficeEditPage } from "./BranchOfficeEditPage";
import { BranchOfficePage } from "./BranchOfficePage";
import { CompanyPage } from "./CompanyPage";
import { HolidayPage } from "./HolidayPage";
import { TeamSetupPage } from "./TeamSetupPage";
import { UserAddPage } from "./UserAddPage";
import { UserEditPage } from "./UserEditPage";
import { UsersPage } from "./UsersPage";
import { WarehousePage } from "./WarehousePage";

const BASE = "/classic/admin/adminDashboard";
const branch = {
  id: "b1",
  name: "Main Street",
  address: { line1: "1 Main St", line2: "", city: "Austin", state: "TX", postal_code: "78701" },
  phone: "512-555-0100",
  npi: "1234567890",
  tax_id_last4: "6789",
  active: true,
  ptan: "",
  taxonomy_code: "",
  time_zone: "",
  default_billing: true,
};
const choice = (value: string, label: string) => ({ value, label });
const sam = { user_id: "u2", email: "sam@example.test", full_name: "Sam Lee", role: "admin", role_label: "Tenant Administrator", is_you: false };

// The pages are large; on a busy machine a first render can pass the 5 s default.
vi.setConfig({ testTimeout: 30_000 });

beforeEach(() => {
  ws.fetchPersonAccess.mockRejectedValue(new ApiError(403, "permission_denied", "no"));
  ws.fetchRoles.mockResolvedValue([]);
  ws.fetchBranches.mockResolvedValue([branch]);
  ws.fetchPeople.mockResolvedValue({ members: [sam], invitations: [] });
  ws.fetchAccounts.mockResolvedValue([]);
  ws.fetchProfile.mockResolvedValue({
    legal_name: "Example Medical LLC",
    tax_id: "",
    npi: "",
    address: { line1: "", line2: "", city: "", state: "", postal_code: "" },
    go_live_date: null,
    complete: true,
    medical: true,
  });
  ws.fetchBranchChoices.mockResolvedValue({
    tax_id_types: [choice("ein", "EIN")],
    contact_methods: [choice("fax", "Fax")],
    contract_types: [choice("contracted", "Contracted")],
    payment_providers: [choice("run_payments", "Run Payments")],
  });
  ws.fetchStaffProfileChoices.mockResolvedValue({
    user_types: [choice("technician", "Technician")],
    booking_types: [],
    team_types: [],
    technician_types: [],
    skill_sets: [],
    order_group_types: [],
  });
  ws.fetchActivity.mockResolvedValue([]);
  ws.fetchTeams.mockResolvedValue([]);
  billing.fetchSchedules.mockResolvedValue({ rows: [{ id: "fs1", name: "Standard 2027", active: true }], total: 1 });
  orderTypes.fetchOrderTypes.mockResolvedValue([{ code: "CPAP", label: "CPAP Setup", active: true }]);
  coverage.fetchPayers.mockResolvedValue({ rows: [{ payer_id: "P1", name: "Example Health Plan" }], total: 1 });
  dir.fetchPeople.mockResolvedValue({ rows: [{ id: "d1", first_name: "Ana", last_name: "Diaz" }], total: 1 });
  dir.fetchPlaces.mockResolvedValue({ rows: [{ id: "p1", name: "North Clinic" }], total: 1 });
  inv.fetchLocations.mockResolvedValue([]);
  inv.fetchServiceAreas.mockResolvedValue([]);
  ops.listSchedulingHolidayRulesApiV1TenantsTenantIdSchedulingHolidayRulesGet.mockResolvedValue({
    rules: [],
    observed_rules: { actual: "On the day", nearest_weekday: "Nearest weekday" },
  });
});
afterEach(() => vi.clearAllMocks());

describe("User & Permission", () => {
  it("lists the users with the old columns and both tabs", { timeout: 30_000 }, async () => {
    ws.fetchPeople.mockResolvedValue({
      members: [sam],
      invitations: [{ id: "i1", email: "new@example.test", role: "member", role_label: "Member", state: "pending" }],
    });
    ws.fetchAccounts.mockResolvedValue([
      {
        user_id: "u2",
        status: "active",
        deactivated_at: null,
        locked: false,
        two_step: true,
        verified: true,
        last_signed_in_at: "2026-12-01T10:00:00Z",
        created_at: "2026-03-04T10:00:00Z",
      },
    ]);
    showAdmin(<UsersPage />, { path: `${BASE}/users` });
    const grid = await screen.findByRole("table", { name: "Users" });
    expect(await within(grid).findByText("Sam Lee")).toBeTruthy();
    for (const header of ["Status", "User Name", "Name", "Role", "Email", "Created On", "Last Seen", "Action"])
      expect(within(grid).getByRole("columnheader", { name: header })).toBeTruthy();
    expect(screen.getByText("new@example.test")).toBeTruthy();
    expect(screen.queryByText("Coming soon")).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "User Login Audit" }));
    expect(await screen.findByText("Not recorded")).toBeTruthy();
  });

  it("imports users from a CSV file", async () => {
    ws.inviteMany.mockResolvedValue({ results: [{ email: "kim@example.test", role: "member", outcome: "invited", message: "" }], people: { members: [], invitations: [] } });
    showAdmin(<UsersPage />, { path: `${BASE}/users` });
    fireEvent.click(await screen.findByRole("button", { name: "Import Users" }));
    const dialog = screen.getByRole("dialog");
    const file = new File(["email,role\nkim@example.test,\n"], "people.csv", { type: "text/csv" });
    fireEvent.change(within(dialog).getByLabelText("File"), { target: { files: [file] } });
    fireEvent.click(await within(dialog).findByRole("button", { name: /^Invite 1/ }));
    await waitFor(() => expect(ws.inviteMany).toHaveBeenCalledWith("t1", [{ email: "kim@example.test", role: "member" }]));
    expect(await within(dialog).findByText(/kim@example.test: invited/)).toBeTruthy();
  });

  it("adds a user by inviting the email with the role and the work profile", async () => {
    ws.invitePerson.mockResolvedValue({ members: [], invitations: [] });
    inv.fetchLocations.mockResolvedValue([{ id: "w1", code: "WH1", name: "Back Room", kind: "warehouse", active: true }]);
    const { router } = showAdmin(<UserAddPage />, { path: `${BASE}/users/addUser` });
    expect(screen.getByLabelText(/^Password/)).toHaveProperty("disabled", true);
    fireEvent.change(screen.getByLabelText(/^First Name/), { target: { value: "Pat" } });
    fireEvent.change(screen.getByLabelText(/^Email/), { target: { value: "pat@example.test" } });
    fireEvent.change(screen.getByLabelText(/^Role/), { target: { value: "admin" } });
    await screen.findByRole("option", { name: "Technician" });
    fireEvent.change(screen.getByLabelText(/^User Type/), { target: { value: "technician" } });
    fireEvent.change(screen.getByLabelText(/^Timezone/), { target: { value: "America/Chicago" } });
    await screen.findByRole("option", { name: "Back Room" });
    fireEvent.change(screen.getByLabelText(/^Warehouse/), { target: { value: "w1" } });
    await screen.findByRole("option", { name: "Example Health Plan" });
    fireEvent.change(screen.getByLabelText(/^Insurance/), { target: { value: "P1" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(ws.invitePerson).toHaveBeenCalledWith("t1", {
        email: "pat@example.test",
        role: "admin",
        profile: { ...emptyStaffProfile(), first_name: "Pat", user_type: "technician", time_zone: "America/Chicago", warehouse_id: "w1", payer_id: "P1" },
      }),
    );
    await waitFor(() => expect(router.state.location.pathname).toBe(`${BASE}/users`));
  });

  it("edits a user's work profile with the role", async () => {
    ws.fetchMemberProfile.mockResolvedValue({ ...emptyStaffProfile(), phone: "5125550100" });
    ws.saveMemberProfile.mockImplementation((_t: string, _u: string, body: unknown) => Promise.resolve(body));
    showAdmin(<UserEditPage />, { path: `${BASE}/users/:userId`, at: `${BASE}/users/u2` });
    const phone = await screen.findByLabelText(/^Phone/);
    await waitFor(() => expect(phone).toHaveProperty("value", "5125550100"));
    fireEvent.change(screen.getByLabelText(/^Branch Office/), { target: { value: "b1" } });
    fireEvent.click(screen.getByRole("button", { name: "Update" }));
    await waitFor(() =>
      expect(ws.saveMemberProfile).toHaveBeenCalledWith("t1", "u2", { ...emptyStaffProfile(), phone: "5125550100", branch_id: "b1" }),
    );
    expect(ws.changeMemberRole).not.toHaveBeenCalled();
  });
});

describe("Branch Office", () => {
  it("adds a branch through the API with its details", async () => {
    ws.addBranch.mockResolvedValue({ ...branch, id: "b2" });
    showAdmin(<BranchOfficeEditPage />, { path: `${BASE}/branch-office/:branchId`, at: `${BASE}/branch-office/new` });
    fireEvent.change(await screen.findByLabelText(/^Branch Name/), { target: { value: "North" } });
    fireEvent.change(screen.getByLabelText(/^NPI/), { target: { value: "1112223334" } });
    fireEvent.change(screen.getByLabelText(/^Branch No/), { target: { value: "12" } });
    fireEvent.change(screen.getByLabelText(/^Bank Account/), { target: { value: "000123456789" } });
    fireEvent.click(screen.getByLabelText("In-House"));
    await screen.findByRole("option", { name: "Example Medical LLC" });
    fireEvent.change(screen.getByLabelText(/^Company/), { target: { value: "Example Medical LLC" } });
    await screen.findByRole("option", { name: "Standard 2027" });
    fireEvent.change(screen.getByLabelText(/^Fee Schedule/), { target: { value: "fs1" } });
    fireEvent.change(screen.getByLabelText(/^Payment Provider/), { target: { value: "run_payments" } });
    fireEvent.change(screen.getAllByLabelText(/^Address 1/)[1]!, { target: { value: "PO Box 9" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(ws.addBranch).toHaveBeenCalledWith(
        "t1",
        expect.objectContaining({
          name: "North",
          npi: "1112223334",
          default_billing: false,
          bank_account: "000123456789",
          details: expect.objectContaining({
            in_house: true,
            branch_no: "12",
            company: "Example Medical LLC",
            fee_schedule_id: "fs1",
            payment_provider: "run_payments",
            pay_to: expect.objectContaining({ line1: "PO Box 9" }),
          }),
        }),
      ),
    );
    expect(screen.queryByText("Coming soon")).toBeNull();
  });

  it("refuses a wrong CLIA before saving", async () => {
    showAdmin(<BranchOfficeEditPage />, { path: `${BASE}/branch-office/:branchId`, at: `${BASE}/branch-office/new` });
    fireEvent.change(await screen.findByLabelText(/^Branch Name/), { target: { value: "North" } });
    fireEvent.change(screen.getByLabelText(/^Performing Facility CLIA/), { target: { value: "123" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("CLIA must be 10 letters or digits")).toBeTruthy();
    expect(ws.addBranch).not.toHaveBeenCalled();
  });

  it("lists and adds delivery ticket templates", async () => {
    ws.fetchBranches.mockResolvedValue([
      {
        ...branch,
        details: {
          ...emptyBranchDetails(),
          ticket_templates: [{ id: "tt1", order_type: "CPAP", active: true, created_at: "2026-11-01T00:00:00Z", created_by: "u2" }],
        },
      },
    ]);
    ws.addTicketTemplate.mockResolvedValue(branch);
    ws.setTicketTemplateActive.mockResolvedValue(branch);
    showAdmin(<BranchOfficeEditPage />, { path: `${BASE}/branch-office/:branchId`, at: `${BASE}/branch-office/b1` });
    fireEvent.click(await screen.findByRole("tab", { name: "Delivery Ticket Template" }));
    const grid = await screen.findByRole("table", { name: "Delivery Ticket Template" });
    expect(await within(grid).findByText("CPAP Setup")).toBeTruthy();
    expect(await within(grid).findByText("Sam Lee")).toBeTruthy();
    fireEvent.click(within(grid).getByRole("button", { name: "Deactivate" }));
    await waitFor(() => expect(ws.setTicketTemplateActive).toHaveBeenCalledWith("t1", "b1", "tt1", false));
    fireEvent.click(screen.getByRole("button", { name: "Add Template" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(ws.addTicketTemplate).toHaveBeenCalledWith("t1", "b1", ""));
  });

  it("shows the company, fee schedule and contact details in the list", async () => {
    ws.fetchBranches.mockResolvedValue([
      { ...branch, details: { ...emptyBranchDetails(), company: "Example Medical LLC", fee_schedule_id: "fs1", fax: "5125550199" } },
    ]);
    showAdmin(<BranchOfficePage />, { path: `${BASE}/branch-office` });
    expect(await screen.findByText("Example Medical LLC")).toBeTruthy();
    expect(screen.queryByText("Coming soon")).toBeNull();
  });
});

describe("Company", () => {
  it("saves the phone, fax and email", async () => {
    ws.saveProfile.mockResolvedValue({});
    showAdmin(<CompanyPage />, { path: `${BASE}/company` });
    fireEvent.change(await screen.findByLabelText(/^Fax/), { target: { value: "512-555-0199" } });
    fireEvent.change(screen.getByLabelText(/^Email/), { target: { value: "office@example.test" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(ws.saveProfile).toHaveBeenCalledWith("t1", expect.objectContaining({ fax: "512-555-0199", email: "office@example.test", phone: "" })),
    );
  });
});

describe("Team Setup", () => {
  it("lists the teams with who created them", async () => {
    ws.fetchTeams.mockResolvedValue([
      {
        id: "tm1",
        name: "Intake",
        description: "New orders",
        active: true,
        manager: null,
        members: [],
        created_at: "2026-11-01T00:00:00Z",
        updated_at: "",
        created_by: "u2",
        created_by_name: "Sam Lee",
      },
    ]);
    showAdmin(<TeamSetupPage />, { path: `${BASE}/team-setup` });
    expect(await screen.findByText("Intake")).toBeTruthy();
    expect(screen.getByText("New orders")).toBeTruthy();
    expect(screen.getByText("Sam Lee")).toBeTruthy();
  });
});

describe("Holiday", () => {
  it("lists the branch closures with who added them and adds a one-day holiday for every branch", async () => {
    ops.listSchedulingHourExceptionsApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourExceptionsGet.mockResolvedValue({
      exceptions: [{ id: "h1", owner: "branches", owner_id: "b1", day: "2026-12-25", stretches: [], reason: "Christmas", active: true, created_at: "", created_by: "u2" }],
    });
    ops.addSchedulingHourExceptionApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourExceptionsPost.mockResolvedValue({});
    showAdmin(<HolidayPage />, { path: `${BASE}/holidaySetup` });
    expect(await screen.findByText("Christmas")).toBeTruthy();
    expect(await screen.findByText("Sam Lee")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add Holiday" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/^Title/), { target: { value: "New Year" } });
    fireEvent.change(within(dialog).getByLabelText(/^Holiday\s*\*?$/), { target: { value: "2027-01-01" } });
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(ops.addSchedulingHourExceptionApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourExceptionsPost).toHaveBeenCalledWith("t1", "branches", "b1", {
        day: "2027-01-01",
        stretches: [],
        reason: "New Year",
      }),
    );
  });

  it("adds a floating holiday and closes the branches for the year", async () => {
    ops.listSchedulingHourExceptionsApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourExceptionsGet.mockResolvedValue({ exceptions: [] });
    ops.addSchedulingHolidayRuleApiV1TenantsTenantIdSchedulingHolidayRulesPost.mockResolvedValue({ id: "r1" });
    ops.generateSchedulingHolidaysApiV1TenantsTenantIdSchedulingHolidayRulesGeneratePost.mockResolvedValue({ occurrences: [], added: 1 });
    showAdmin(<HolidayPage />, { path: `${BASE}/holidaySetup` });
    fireEvent.click(await screen.findByRole("button", { name: "Add Holiday" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/^Title/), { target: { value: "Thanksgiving" } });
    fireEvent.change(within(dialog).getByLabelText(/^Type/), { target: { value: "floating" } });
    fireEvent.change(within(dialog).getByLabelText(/^Float Month/), { target: { value: "11" } });
    fireEvent.change(within(dialog).getByLabelText(/^Float Weekday/), { target: { value: "3" } });
    fireEvent.change(within(dialog).getByLabelText(/^Float Occurrence/), { target: { value: "4" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(ops.addSchedulingHolidayRuleApiV1TenantsTenantIdSchedulingHolidayRulesPost).toHaveBeenCalledWith(
        "t1",
        expect.objectContaining({ title: "Thanksgiving", kind: "floating", month: 11, weekday: 3, occurrence: 4, day: null, branch_id: null }),
      ),
    );
    const year = new Date().getFullYear();
    await waitFor(() =>
      expect(ops.generateSchedulingHolidaysApiV1TenantsTenantIdSchedulingHolidayRulesGeneratePost).toHaveBeenCalledWith("t1", {
        first_year: year,
        last_year: year,
        branch_ids: ["b1"],
        rule_id: "r1",
      }),
    );
  });

  it("generates the occurrences for a range of years", async () => {
    ops.listSchedulingHourExceptionsApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourExceptionsGet.mockResolvedValue({ exceptions: [] });
    ops.generateSchedulingHolidaysApiV1TenantsTenantIdSchedulingHolidayRulesGeneratePost.mockResolvedValue({ occurrences: [], added: 0 });
    showAdmin(<HolidayPage />, { path: `${BASE}/holidaySetup` });
    fireEvent.click(await screen.findByRole("button", { name: "Generate Occurrence" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/^Start Year/), { target: { value: "2027" } });
    fireEvent.change(within(dialog).getByLabelText(/^End Year/), { target: { value: "2029" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(ops.generateSchedulingHolidaysApiV1TenantsTenantIdSchedulingHolidayRulesGeneratePost).toHaveBeenCalledWith("t1", {
        first_year: 2027,
        last_year: 2029,
        branch_ids: ["b1"],
      }),
    );
  });
});

describe("Warehouse", () => {
  const central = {
    id: "l1",
    code: "WH1",
    name: "Central",
    kind: "warehouse",
    branch_id: null,
    active: true,
    place: { phone: "512-555-0101" },
    details: {},
    created_at: "",
    updated_at: "",
  };

  it("lists the inventory locations as warehouses and saves the details", async () => {
    inv.fetchLocations.mockResolvedValue([central]);
    inv.saveLocation.mockResolvedValue(central);
    showAdmin(<WarehousePage />, { path: `${BASE}/warehouse` });
    fireEvent.click(await screen.findByText("Central"));
    expect(screen.getByText("WH1")).toBeTruthy();
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/^Reorder Point Alert/), { target: { value: "5" } });
    fireEvent.change(within(dialog).getByLabelText(/^Permit Number/), { target: { value: "OX-1" } });
    fireEvent.change(within(dialog).getByLabelText(/^Company Name/), { target: { value: "Example Supply" } });
    fireEvent.click(within(dialog).getByLabelText("Auto Purchases Inventory"));
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(inv.saveLocation).toHaveBeenCalledWith(
        "t1",
        "l1",
        expect.objectContaining({
          details: expect.objectContaining({
            reorder_alert: 5,
            auto_purchase: true,
            permit: expect.objectContaining({ number: "OX-1" }),
            billing: expect.objectContaining({ company: "Example Supply" }),
          }),
        }),
      ),
    );
  });

  it("lists and adds warehouse allocations", async () => {
    inv.fetchLocations.mockResolvedValue([central]);
    inv.fetchServiceAreas.mockResolvedValue([
      {
        id: "a1",
        location_id: "l1",
        postal_code: "78701",
        city: "Austin",
        daily_limit: 4,
        region: "TX",
        weekdays: [0, 2],
        starts_on: null,
        ends_on: null,
        created_at: "",
        updated_at: "",
        created_by: null,
      },
    ]);
    inv.addServiceAreas.mockResolvedValue([]);
    showAdmin(<WarehousePage />, { path: `${BASE}/warehouse` });
    fireEvent.click(await screen.findByRole("tab", { name: "Warehouse Allocation" }));
    const grid = await screen.findByRole("table", { name: "Warehouse Allocation" });
    expect(await within(grid).findByText("78701")).toBeTruthy();
    expect(within(grid).getByText("Mon, Wed")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add Warehouse Allocation" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/^Warehouse/), { target: { value: "l1" } });
    fireEvent.change(within(dialog).getByLabelText(/^Zip Code/), { target: { value: "78702, 78703" } });
    fireEvent.click(within(dialog).getByLabelText("Tue"));
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(inv.addServiceAreas).toHaveBeenCalledWith("t1", "l1", {
        postal_codes: ["78702", "78703"],
        city: "",
        daily_limit: null,
        region: "",
        weekdays: [1],
        starts_on: null,
        ends_on: null,
      }),
    );
  });
});
