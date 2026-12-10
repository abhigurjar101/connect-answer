import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchRoles: vi.fn(),
  fetchRole: vi.fn(),
  copyRole: vi.fn(),
  saveRole: vi.fn(),
  setRoleLevel: vi.fn(),
  deleteRole: vi.fn(),
  fetchPersonAccess: vi.fn(),
  fetchConnections: vi.fn(),
  addConnection: vi.fn(),
  saveConnection: vi.fn(),
  fetchDefinitions: vi.fn(),
  addDraft: vi.fn(),
  saveDraft: vi.fn(),
  listJobsApiV1AdminJobsGet: vi.fn(),
  getJobApiV1AdminJobsCodeGet: vi.fn(),
  runJobNowApiV1AdminJobsCodeRunPost: vi.fn(),
  getBillingSettingsApiV1TenantsTenantIdBillingSettingsGet: vi.fn(),
  listBillingScrubChecksApiV1TenantsTenantIdBillingScrubChecksGet: vi.fn(),
  saveBillingSettingsApiV1TenantsTenantIdBillingSettingsPut: vi.fn(),
  modulesApiV1TenantsTenantIdModulesGet: vi.fn(),
  setModuleApiV1AdminTenantsTenantIdModulesModuleKeyPut: vi.fn(),
  fetchRecords: vi.fn(),
  addRecord: vi.fn(),
  putRecord: vi.fn(),
  fetchMailboxes: vi.fn(),
}));

vi.mock("../../../../features/reference/records", async (original) => ({
  ...(await original<typeof import("../../../../features/reference/records")>()),
  fetchRecords: api.fetchRecords,
  addRecord: api.addRecord,
  putRecord: api.putRecord,
}));
vi.mock("../../../../features/integrations/adminApi", async (original) => ({
  ...(await original<typeof import("../../../../features/integrations/adminApi")>()),
  fetchMailboxes: api.fetchMailboxes,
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
vi.mock("../../../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workspace/api")>()),
  fetchRoles: api.fetchRoles,
  fetchRole: api.fetchRole,
  copyRole: api.copyRole,
  saveRole: api.saveRole,
  setRoleLevel: api.setRoleLevel,
  deleteRole: api.deleteRole,
  fetchPersonAccess: api.fetchPersonAccess,
}));
vi.mock("../../../../features/integrations/api", async (original) => ({
  ...(await original<typeof import("../../../../features/integrations/api")>()),
  fetchConnections: api.fetchConnections,
  addConnection: api.addConnection,
  saveConnection: api.saveConnection,
}));
vi.mock("../../../../features/workflows/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workflows/api")>()),
  fetchDefinitions: api.fetchDefinitions,
  addDraft: api.addDraft,
  saveDraft: api.saveDraft,
}));
vi.mock("@connect/api-contracts", async (original) => ({
  ...(await original<typeof import("@connect/api-contracts")>()),
  listJobsApiV1AdminJobsGet: api.listJobsApiV1AdminJobsGet,
  getJobApiV1AdminJobsCodeGet: api.getJobApiV1AdminJobsCodeGet,
  runJobNowApiV1AdminJobsCodeRunPost: api.runJobNowApiV1AdminJobsCodeRunPost,
  getBillingSettingsApiV1TenantsTenantIdBillingSettingsGet: api.getBillingSettingsApiV1TenantsTenantIdBillingSettingsGet,
  listBillingScrubChecksApiV1TenantsTenantIdBillingScrubChecksGet: api.listBillingScrubChecksApiV1TenantsTenantIdBillingScrubChecksGet,
  saveBillingSettingsApiV1TenantsTenantIdBillingSettingsPut: api.saveBillingSettingsApiV1TenantsTenantIdBillingSettingsPut,
  modulesApiV1TenantsTenantIdModulesGet: api.modulesApiV1TenantsTenantIdModulesGet,
  setModuleApiV1AdminTenantsTenantIdModulesModuleKeyPut: api.setModuleApiV1AdminTenantsTenantIdModulesModuleKeyPut,
}));

import { ApiError } from "../../../../lib/api";
import { showAdmin } from "../testing";
import { BillingConfigPage } from "./BillingConfigPage";
import { ClearingHousePage } from "./ClearingHousePage";
import { JobsPage } from "./JobsPage";
import { elapsed } from "./OrchestrationPages";
import { superadminPages } from "./pages";
import { RoleEditPage, RoleListPage } from "./RolePages";
import { FeaturePage, IncomingEmailPage } from "./SetupListPages";
import { WorkflowStatusPage } from "./WorkflowStatusPage";

const BASE = "/classic/admin/adminDashboard";
const role = (code: string, name: string, built_in: boolean) => ({
  code,
  name,
  description: "",
  built_in,
  based_on: null,
  holders: 0,
  updated_at: null,
});
const sheet = {
  role: role("billing_lead", "Billing Lead", false),
  locked: "",
  features: [
    {
      code: "billing",
      name: "Billing",
      functionalities: [
        { code: "billing.see", name: "See billing", level: "read", fixed: "" },
        { code: "billing.claims.change", name: "Change claims", level: "deny", fixed: "" },
      ],
    },
  ],
};

afterEach(() => vi.clearAllMocks());

const field = (name: string, label: string, kind = "text", required = false) => ({ name, label, kind, required, max_length: null, choices: [], minimum: null, maximum: null });
const list = (owner: string, key: string, fields = [field("name", "Name")]) => ({ list: { owner, key, label: key, unique: "", personal: false, fields }, records: [] });

function ready() {
  api.fetchPersonAccess.mockRejectedValue(new ApiError(403, "permission_denied", "no"));
  api.fetchRecords.mockImplementation((_tenant: string, owner: string, key: string) => Promise.resolve(list(owner, key)));
  api.fetchDefinitions.mockResolvedValue({ rows: [], total: 0 });
}

describe("the Super Admin Function pages", () => {
  it("registers every page with a screen", () => {
    expect(superadminPages.every((page) => page.lazy)).toBe(true);
    expect(superadminPages.map((page) => page.path)).toContain(`${BASE}/role/:code`);
  });

  it("lists the roles and clones one", { timeout: 20_000 }, async () => {
    ready();
    api.fetchRoles.mockResolvedValue([role("owner", "Owner", true), role("billing_lead", "Billing Lead", false)]);
    api.copyRole.mockResolvedValue({ ...sheet, role: role("billing_two", "Billing Two", false) });
    const { router } = showAdmin(<RoleListPage />, { path: `${BASE}/role` });
    expect(await screen.findByText("Billing Lead")).toBeTruthy();
    expect(screen.getAllByText("System").length).toBeGreaterThan(1);
    fireEvent.click(screen.getByRole("button", { name: "Clone Role" }));
    const dialog = screen.getByRole("dialog", { name: "Clone Role" });
    fireEvent.change(within(dialog).getByLabelText(/Copy From/), { target: { value: "billing_lead" } });
    fireEvent.change(within(dialog).getByLabelText(/Copy To/), { target: { value: "Billing Two" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Clone" }));
    await waitFor(() => expect(api.copyRole).toHaveBeenCalledWith("t1", { from_role: "billing_lead", name: "Billing Two", description: "" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`${BASE}/role/billing_two`));
  });

  it("saves a role's permission levels", async () => {
    ready();
    api.fetchRole.mockResolvedValue(sheet);
    api.setRoleLevel.mockResolvedValue(sheet);
    showAdmin(<RoleEditPage />, { path: `${BASE}/role/:code`, at: `${BASE}/role/billing_lead?tab=permissions` });
    const full = await screen.findByRole("radio", { name: "Change claims: Full Control" });
    fireEvent.click(full);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.setRoleLevel).toHaveBeenCalledWith("t1", "billing_lead", "billing.claims.change", "write"));
  });

  it("shows a workflow's statuses and saves a description as a draft", async () => {
    ready();
    const definition = {
      id: "d1",
      record_type: "order",
      name: "Orders",
      version: 1,
      state: "approved",
      stages: [{ key: "open", label: "Open", order: 1, kind: "start", active: true }],
      moves: [],
      created_at: "2026-11-01T00:00:00Z",
    };
    api.fetchDefinitions.mockResolvedValue({ rows: [definition], total: 1 });
    api.addDraft.mockResolvedValue({ ...definition, id: "d2", state: "draft", version: 2 });
    api.saveDraft.mockResolvedValue({});
    showAdmin(<WorkflowStatusPage />, { path: `${BASE}/work-flow-status` });
    expect(await screen.findByRole("button", { name: "Orders" })).toBeTruthy();
    expect(screen.getByText("open")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/Description/), { target: { value: "New order" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.saveDraft).toHaveBeenCalledWith("t1", "d2", { stages: [expect.objectContaining({ key: "open", label: "New order" })] }),
    );
  });

  it("adds a clearing house as a connection", async () => {
    ready();
    api.fetchConnections.mockResolvedValue({
      rows: [
        { id: "c1234567x", name: "Availity", adapter: "clearing_house", active: true, settings: { display_name: "Availity EDI" } },
        { id: "c2", name: "Lab feed", adapter: "", active: true, settings: {} },
      ],
      total: 2,
    });
    api.addConnection.mockResolvedValue({});
    showAdmin(<ClearingHousePage />, { path: `${BASE}/clearingHouseSetup` });
    expect(await screen.findByText("Availity EDI")).toBeTruthy();
    expect(screen.queryByText("Lab feed")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Add Clearing House" }));
    const dialog = screen.getByRole("dialog", { name: "Clearing House Setup" });
    fireEvent.change(within(dialog).getByLabelText(/Clearing House Name/), { target: { value: "Optum" } });
    fireEvent.change(within(dialog).getByLabelText("Submitter ID - ISA06"), { target: { value: "SUB1" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.addConnection).toHaveBeenCalledWith(
        "t1",
        expect.objectContaining({ name: "Optum", adapter: "clearing_house", settings: { use: "both", isa06_submitter_id: "SUB1" } }),
      ),
    );
  });

  it("changes how strictly a billing check applies", async () => {
    ready();
    api.getBillingSettingsApiV1TenantsTenantIdBillingSettingsGet.mockResolvedValue({ rental_cap_months: 13, scrub_checks: {} });
    api.listBillingScrubChecksApiV1TenantsTenantIdBillingScrubChecksGet.mockResolvedValue({
      checks: [{ key: "missing_npi", label: "The NPI is missing", severity: "error" }],
    });
    api.saveBillingSettingsApiV1TenantsTenantIdBillingSettingsPut.mockResolvedValue({});
    showAdmin(<BillingConfigPage />, { path: `${BASE}/billingConfig` });
    fireEvent.click(await screen.findByText("The NPI is missing"));
    const dialog = screen.getByRole("dialog", { name: "Edit Validation Error" });
    fireEvent.change(within(dialog).getByLabelText("Error Type"), { target: { value: "warning" } });
    fireEvent.change(within(dialog).getByLabelText("Error Message"), { target: { value: "Add the NPI" } });
    fireEvent.change(within(dialog).getByLabelText("Error Description"), { target: { value: "Every claim needs the doctor's NPI." } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.saveBillingSettingsApiV1TenantsTenantIdBillingSettingsPut).toHaveBeenCalledWith("t1", {
        rental_cap_months: 13,
        scrub_checks: { missing_npi: "warning" },
        scrub_words: { missing_npi: "Add the NPI" },
      }),
    );
    await waitFor(() =>
      expect(api.putRecord).toHaveBeenCalledWith("t1", "billing", "scrub_notes", undefined, {
        values: { check_key: "missing_npi", description: "Every claim needs the doctor's NPI." },
      }),
    );
  });

  it("lists jobs and queues one to run now", async () => {
    ready();
    api.listJobsApiV1AdminJobsGet.mockResolvedValue({
      jobs: [{ code: "eligibility_batch", module: "coverage", active: true, every_seconds: 3600, next_run_at: null, schedule_state: "ok", per_organization: true, switched_off: 0, last_run: null, pending: 0 }],
    });
    api.getJobApiV1AdminJobsCodeGet.mockResolvedValue({ job: {}, runs: [], pending: [], switched_off: [] });
    api.runJobNowApiV1AdminJobsCodeRunPost.mockResolvedValue({});
    showAdmin(<JobsPage />, { path: `${BASE}/jobs` });
    expect(await screen.findByText("Every 1 hour(s)")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Run Now" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/Reason/), { target: { value: "catch up" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Run Now" }));
    await waitFor(() => expect(api.runJobNowApiV1AdminJobsCodeRunPost).toHaveBeenCalledWith("eligibility_batch", { reason: "catch up" }));
  });

  it("shows the API's refusal for staff-only jobs", async () => {
    ready();
    api.listJobsApiV1AdminJobsGet.mockRejectedValue(new ApiError(403, "forbidden", "Only platform staff can see jobs."));
    showAdmin(<JobsPage />, { path: `${BASE}/jobs` });
    expect(await screen.findByText(/Only platform staff/)).toBeTruthy();
  });

  it("lists the organization's features and adds one that is off", async () => {
    ready();
    api.modulesApiV1TenantsTenantIdModulesGet.mockResolvedValue([
      { key: "billing", name: "Billing", description: "Claims and payments", enabled: true },
      { key: "resupply", name: "Resupply", description: "Resupply campaigns", enabled: false },
    ]);
    api.setModuleApiV1AdminTenantsTenantIdModulesModuleKeyPut.mockResolvedValue({});
    showAdmin(<FeaturePage />, { path: `${BASE}/feature` });
    expect(await screen.findByText("Claims and payments")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Turn off" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add Feature" }));
    const dialog = screen.getByRole("dialog", { name: "Add Feature" });
    fireEvent.change(within(dialog).getByLabelText(/Feature/), { target: { value: "resupply" } });
    fireEvent.change(within(dialog).getByLabelText(/Reason/), { target: { value: "Signed up" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.setModuleApiV1AdminTenantsTenantIdModulesModuleKeyPut).toHaveBeenCalledWith("t1", "resupply", { enabled: true, reason: "Signed up" }),
    );
  });

  it("adds an incoming email provider and shows the mailboxes' setup answer", async () => {
    ready();
    api.fetchRecords.mockResolvedValue(
      list("messaging", "email_providers", [
        field("name", "Email Provider Name", "text", true),
        field("attachment_size", "Attachment Size", "number"),
        field("smtp_host", "SMTP Host", "text", true),
        field("smtp_port", "SMTP Port", "number", true),
      ]),
    );
    api.fetchMailboxes.mockResolvedValue({ mailboxes: [], purposes: {}, app_set_up: false, needs_owner_account: "Mailboxes need the owner's Microsoft 365 app." });
    api.addRecord.mockResolvedValue({});
    showAdmin(<IncomingEmailPage />, { path: `${BASE}/connectEmailConf` });
    expect(await screen.findByText("Mailboxes need the owner's Microsoft 365 app.")).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Add Email Provider" }));
    const dialog = screen.getByRole("dialog", { name: "Email Provider" });
    fireEvent.change(within(dialog).getByLabelText(/Email Provider Name/), { target: { value: "Office" } });
    fireEvent.change(within(dialog).getByLabelText(/SMTP Host/), { target: { value: "smtp.example.test" } });
    fireEvent.change(within(dialog).getByLabelText(/SMTP Port/), { target: { value: "587" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.addRecord).toHaveBeenCalledWith("t1", "messaging", "email_providers", {
        values: expect.objectContaining({ name: "Office", smtp_host: "smtp.example.test", smtp_port: 587 }),
        active: true,
      }),
    );
  });

  it("times an orchestration", () => {
    expect(elapsed("2026-12-01T10:00:00Z", "2026-12-01T11:02:03Z")).toBe("01:02:03");
  });
});
