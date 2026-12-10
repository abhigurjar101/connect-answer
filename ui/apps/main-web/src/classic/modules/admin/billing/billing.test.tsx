import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchPayers: vi.fn(),
  addPayer: vi.fn(),
  savePayer: vi.fn(),
  setPayerActive: vi.fn(),
  fetchSchedules: vi.fn(),
  addSchedule: vi.fn(),
  saveSchedule: vi.fn(),
  fetchVersions: vi.fn(),
  fetchVersion: vi.fn(),
  addVersion: vi.fn(),
  fetchChecks: vi.fn(),
  fetchCatalogue: vi.fn(),
  mapPayer: vi.fn(),
  fetchPersonAccess: vi.fn(),
  listForms: vi.fn(),
  saveForm: vi.fn(),
  removeForm: vi.fn(),
  lists: vi.fn(),
  hcpcs: vi.fn(),
  saveHcpcs: vi.fn(),
  settings: vi.fn(),
  changes: vi.fn(),
  ruleSets: vi.fn(),
  definitions: vi.fn(),
  documents: vi.fn(),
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
vi.mock("@connect/api-contracts", async (original) => ({
  ...(await original<typeof import("@connect/api-contracts")>()),
  listBillingPayerFormsApiV1TenantsTenantIdBillingPayerFormsGet: api.listForms,
  saveBillingPayerFormApiV1TenantsTenantIdBillingPayerFormsPayerIdPut: api.saveForm,
  removeBillingPayerFormApiV1TenantsTenantIdBillingPayerFormsPayerIdRemovePost: api.removeForm,
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet: api.lists,
  listReferenceHcpcsCodesApiV1TenantsTenantIdReferenceCodesHcpcsGet: api.hcpcs,
  saveReferenceHcpcsCodeApiV1TenantsTenantIdReferenceCodesHcpcsCodePut: api.saveHcpcs,
  listEligibilityPayerSettingsApiV1TenantsTenantIdCoverageEligibilityPayerSettingsGet: api.settings,
  listAuditChangesApiV1TenantsTenantIdAuditChangesGet: api.changes,
}));
vi.mock("../../../../features/rules/api", async (original) => ({
  ...(await original<typeof import("../../../../features/rules/api")>()),
  fetchRuleSets: api.ruleSets,
}));
vi.mock("../../../../features/workflows/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workflows/api")>()),
  fetchDefinitions: api.definitions,
}));
vi.mock("../../../../features/documents/api", async (original) => ({
  ...(await original<typeof import("../../../../features/documents/api")>()),
  fetchDocuments: api.documents,
}));
vi.mock("../../../../features/coverage/api", async (original) => ({
  ...(await original<typeof import("../../../../features/coverage/api")>()),
  fetchPayers: api.fetchPayers,
  addPayer: api.addPayer,
  savePayer: api.savePayer,
  setPayerActive: api.setPayerActive,
}));
vi.mock("../../../../features/billing/api", async (original) => ({
  ...(await original<typeof import("../../../../features/billing/api")>()),
  fetchSchedules: api.fetchSchedules,
  addSchedule: api.addSchedule,
  saveSchedule: api.saveSchedule,
  fetchVersions: api.fetchVersions,
  fetchVersion: api.fetchVersion,
  addVersion: api.addVersion,
  fetchChecks: api.fetchChecks,
}));
vi.mock("../../../../features/eligibility/api", async (original) => ({
  ...(await original<typeof import("../../../../features/eligibility/api")>()),
  fetchCatalogue: api.fetchCatalogue,
  mapPayer: api.mapPayer,
}));
vi.mock("../../../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workspace/api")>()),
  fetchPersonAccess: api.fetchPersonAccess,
}));

import { ApiError } from "../../../../lib/api";
import { showAdmin } from "../testing";
import { HcpcsCodePage } from "./CodeListPages";
import { FeeSchedulePage } from "./FeeSchedulePage";
import { InsuranceProviderListPage } from "./InsuranceProviderListPage";
import { InsuranceProviderPage } from "./InsuranceProviderPage";
import { PayerManagementPage } from "./PayerManagementPage";

const BASE = "/classic/admin/adminDashboard";

const payer = {
  payer_id: "AETNA",
  name: "Aetna",
  aliases: [],
  route: "",
  route_ids: { claims: "60054" },
  record_id: "5b0c0c6e-1a2b-5c3d-8e4f-000000000001",
  details: { group: "G-100", tax_type: "EIN" },
  medicare: false,
  phone: "800-555-0100",
  fax: "",
  claims_address: "PO Box 1, Lexington KY",
  website: "aetna.example",
  notes: "Call before billing",
  active: true,
  auth_fax: "",
  appeal_days: 90,
  source: "manual",
  states: ["KY"],
  member_prefixes: [],
};

const schedule = {
  id: "s1",
  name: "Aetna 2026",
  payer_id: "AETNA",
  branch_id: null,
  region: "",
  currency: "USD",
  active: true,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  source: "manual",
};

const line = { code: "E0601", price_type: "rental", charge_cents: 12500, allowed_cents: 9000, authorization_required: true, max_units: 1, modifiers: ["RR"] };

function ready() {
  api.fetchPersonAccess.mockRejectedValue(new ApiError(403, "permission_denied", "no"));
  api.fetchPayers.mockResolvedValue({ rows: [payer], total: 1 });
  api.fetchSchedules.mockResolvedValue({ rows: [schedule], total: 1 });
  api.listForms.mockResolvedValue({ forms: [{ payer_id: "AETNA", form: "cms1500", form_label: "CMS-1500", type_of_bill: "", updated_at: "" }] });
  api.fetchChecks.mockResolvedValue([{ key: "missing_npi", label: "The rendering NPI is missing", severity: "error" }]);
  api.fetchVersions.mockResolvedValue([{ id: "v1", number: 1, effective_from: "2026-01-01", note: "", created_at: "", by_module: "" }]);
  api.fetchVersion.mockResolvedValue({ version: { id: "v1", number: 1 }, lines: [line] });
  api.lists.mockResolvedValue({ lists: [] });
  api.hcpcs.mockResolvedValue({ codes: [], total: 0 });
  api.settings.mockResolvedValue({ settings: [] });
  api.changes.mockResolvedValue({ changes: [] });
  api.ruleSets.mockResolvedValue({ rows: [], total: 0 });
  api.definitions.mockResolvedValue({ rows: [], total: 0 });
  api.documents.mockResolvedValue({ rows: [], total: 0 });
}

afterEach(() => vi.clearAllMocks());

beforeAll(async () => {
  await import("./InsuranceProviderPage");
  await import("./FeeSchedulePage");
}, 60_000);

describe("Billing Setup: Insurance Provider", () => {
  it("lists the providers with their fee schedule and claim form", async () => {
    ready();
    showAdmin(<InsuranceProviderListPage />, { path: `${BASE}/insuranceProvider` });
    const grid = await screen.findByRole("table", { name: "Insurance Provider" }, { timeout: 10_000 });
    expect(await within(grid).findByText("Aetna")).toBeTruthy();
    expect(await within(grid).findByText("Aetna 2026")).toBeTruthy();
    expect(await within(grid).findByText("CMS-1500")).toBeTruthy();
    expect(within(grid).getByText("60054")).toBeTruthy();
    expect(within(grid).getByText("G-100")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add Insurance Provider" })).toBeTruthy();
  }, 30_000);

  it("adds a provider with its claim form", async () => {
    ready();
    api.addPayer.mockResolvedValue({ ...payer, payer_id: "HUMANA", name: "Humana" });
    api.saveForm.mockResolvedValue({});
    showAdmin(<InsuranceProviderPage />, { path: `${BASE}/insuranceProvider/:payerId`, at: `${BASE}/insuranceProvider/new` });
    fireEvent.change(await screen.findByLabelText(/^Provider Name/, {}, { timeout: 10_000 }), { target: { value: "Humana" } });
    fireEvent.change(screen.getByLabelText(/^Provider Code/), { target: { value: "HUMANA" } });
    fireEvent.change(screen.getByLabelText(/^Billing Payer/), { target: { value: "61101" } });
    fireEvent.change(screen.getByLabelText(/^Claim Form/), { target: { value: "cms1500" } });
    fireEvent.change(screen.getByLabelText(/^Tax ID/), { target: { value: "12-3456789" } });
    fireEvent.change(screen.getByLabelText(/^Group/), { target: { value: "G-7" } });
    fireEvent.click(screen.getByLabelText(/^Facility Billing/));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.addPayer).toHaveBeenCalledWith(
        "t1",
        "HUMANA",
        expect.objectContaining({
          name: "Humana",
          route: "",
          route_ids: { claims: "61101" },
          eligibility_identity: expect.objectContaining({ tax_id: "12-3456789" }),
          details: { group: "G-7", facility_billing: true },
        }),
      ),
    );
    await waitFor(() => expect(api.saveForm).toHaveBeenCalledWith("t1", "HUMANA", { form: "cms1500", type_of_bill: "" }));
  }, 30_000);

  it("opens a provider on its tabs and saves its note", async () => {
    ready();
    api.savePayer.mockResolvedValue(payer);
    showAdmin(<InsuranceProviderPage />, { path: `${BASE}/insuranceProvider/:payerId`, at: `${BASE}/insuranceProvider/AETNA` });
    expect(((await screen.findByLabelText(/^Provider Name/, {}, { timeout: 10_000 })) as HTMLInputElement).value).toBe("Aetna");
    expect(await screen.findByText("The rendering NPI is missing")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Notes" }));
    fireEvent.change(screen.getByLabelText("Note"), { target: { value: "Fax first" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.savePayer).toHaveBeenCalledWith("t1", "AETNA", expect.objectContaining({ notes: "Fax first", name: "Aetna", route_ids: { claims: "60054" } })),
    );
  }, 30_000);

  it("shows a provider's change history", async () => {
    ready();
    api.changes.mockResolvedValue({
      changes: [
        {
          id: "c1",
          occurred_at: "2026-12-01T10:00:00Z",
          actor_kind: "person",
          actor_id: null,
          record_type: "coverage_payers",
          record_id: "t1:AETNA",
          action: "changed",
          fields: ["details", "name"],
          archived: false,
        },
      ],
    });
    showAdmin(<InsuranceProviderPage />, { path: `${BASE}/insuranceProvider/:payerId`, at: `${BASE}/insuranceProvider/AETNA` });
    fireEvent.click(await screen.findByRole("tab", { name: "History" }, { timeout: 10_000 }));
    expect(await screen.findByText("Changed: details, name")).toBeTruthy();
    expect(api.changes).toHaveBeenCalledWith("t1", expect.objectContaining({ record_type: "coverage_payers", record_id: "t1:AETNA" }));
  }, 30_000);
});

describe("Billing Setup: Fee Schedule", () => {
  it("shows a schedule's lines and adds one as a new version", async () => {
    ready();
    api.addVersion.mockResolvedValue({});
    showAdmin(<FeeSchedulePage />, { path: `${BASE}/feeSchedule/:scheduleId`, at: `${BASE}/feeSchedule/s1` });
    const grid = await screen.findByRole("table", { name: "Fee Schedule Detail" }, { timeout: 10_000 });
    expect(await within(grid).findByText("E0601")).toBeTruthy();
    expect(within(grid).getByText("125.00")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add Fee Schedule Detail" }));
    const dialog = await screen.findByRole("dialog", { name: "Add Fee Schedule Detail" });
    fireEvent.change(within(dialog).getByLabelText(/^HCPCS$|^HCPCS \*/), { target: { value: "a7030" } });
    fireEvent.change(within(dialog).getAllByLabelText(/^Charge/)[0]!, { target: { value: "45.5" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.addVersion).toHaveBeenCalledWith(
        "t1",
        "s1",
        expect.objectContaining({ lines: [line, expect.objectContaining({ code: "A7030", charge_cents: 4550 })] }),
      ),
    );
  }, 30_000);

  it("adds a fee schedule for a payer", async () => {
    ready();
    api.addSchedule.mockResolvedValue(schedule);
    showAdmin(<FeeSchedulePage />, { path: `${BASE}/feeSchedule` });
    fireEvent.click(await screen.findByRole("tab", { name: "Fee Schedule" }, { timeout: 10_000 }));
    expect(await screen.findByText("Aetna 2026")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add Fee Schedule" }));
    const dialog = await screen.findByRole("dialog", { name: "Fee Schedules" });
    fireEvent.change(within(dialog).getByLabelText(/^Description/), { target: { value: "Aetna 2027" } });
    fireEvent.change(within(dialog).getByLabelText(/^Insurance Provider/), { target: { value: "AETNA" } });
    fireEvent.change(within(dialog).getByLabelText(/^Comments/), { target: { value: "Quarterly" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.addSchedule).toHaveBeenCalledWith("t1", { name: "Aetna 2027", payer_id: "AETNA", region: "", currency: "USD", comments: "Quarterly" }),
    );
  }, 30_000);
});

describe("Billing Setup: Insurance Payer and code tables", () => {
  it("lists the eligibility payers and edits a billing payer", async () => {
    ready();
    api.fetchCatalogue.mockResolvedValue({ rows: [{ payer_id: "00192", name: "Aetna Eligibility", eligibility: true, refreshed_at: "", rules_at: null }], total: 1, connected: true });
    api.savePayer.mockResolvedValue(payer);
    showAdmin(<PayerManagementPage />, { path: `${BASE}/payerManagement` });
    expect(await screen.findByText("Aetna Eligibility", {}, { timeout: 10_000 })).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Billing Payer" }));
    const grid = await screen.findByRole("table", { name: "Billing Payer" });
    fireEvent.click(await within(grid).findByText("Aetna"));
    const dialog = await screen.findByRole("dialog", { name: "Billing Payer" });
    fireEvent.change(within(dialog).getByLabelText(/^Clearing House/), { target: { value: "99999" } });
    fireEvent.click(within(dialog).getByLabelText(/^835 ERA/));
    fireEvent.click(within(dialog).getByRole("button", { name: "Update" }));
    await waitFor(() =>
      expect(api.savePayer).toHaveBeenCalledWith(
        "t1",
        "AETNA",
        expect.objectContaining({ route_ids: { claims: "99999" }, notes: "Call before billing", details: expect.objectContaining({ edi_835: true }) }),
      ),
    );
  }, 30_000);

  it("lists the HCPCS codes and adds one by hand", async () => {
    ready();
    api.hcpcs.mockResolvedValue({
      codes: [
        {
          code: "E0601",
          short_description: "Cpap device",
          long_description: "",
          penalty: false,
          category: "",
          kind: "",
          legacy_code: "",
          active: true,
          by_hand: false,
          pricing_indicator: "36",
          terminated_on: null,
          created_at: null,
          created_by: null,
        },
      ],
      total: 1,
    });
    api.saveHcpcs.mockResolvedValue({});
    showAdmin(<HcpcsCodePage />, { path: `${BASE}/hcpcCode` });
    const grid = await screen.findByRole("table", { name: "HCPCS / CPT Code" }, { timeout: 10_000 });
    expect(await within(grid).findByText("Cpap device")).toBeTruthy();
    expect(screen.queryByText("Coming soon")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Add HCPCS / CPT Code" }));
    const dialog = await screen.findByRole("dialog", { name: "HCPCS Code Management" });
    fireEvent.click(within(dialog).getByLabelText(/^Use as Penalty Code/));
    fireEvent.change(within(dialog).getByLabelText(/^HCPCS Code/), { target: { value: "a9999" } });
    fireEvent.change(within(dialog).getByLabelText(/^Description/), { target: { value: "Our own supply" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.saveHcpcs).toHaveBeenCalledWith("t1", "A9999", expect.objectContaining({ short_description: "Our own supply", penalty: true, active: true })),
    );
  }, 30_000);
});
