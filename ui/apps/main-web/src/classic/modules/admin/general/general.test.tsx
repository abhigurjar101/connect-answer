import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const ops = vi.hoisted(() => ({
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet: vi.fn(),
  saveReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyPut: vi.fn(),
  resetReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyDelete: vi.fn(),
}));
const data = vi.hoisted(() => ({
  fetchPersonAccess: vi.fn(),
  fetchTemplates: vi.fn(),
  saveTemplate: vi.fn(),
  fetchPrograms: vi.fn(),
  addProgram: vi.fn(),
  fetchRuleSets: vi.fn(),
  fetchDevices: vi.fn(),
  fetchBranches: vi.fn(),
  fetchRecords: vi.fn(),
  putRecord: vi.fn(),
}));
vi.mock("../../../../features/reference/records", async (original) => ({
  ...(await original<typeof import("../../../../features/reference/records")>()),
  fetchRecords: data.fetchRecords,
  putRecord: data.putRecord,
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
  fetchPersonAccess: data.fetchPersonAccess,
  fetchBranches: data.fetchBranches,
}));
vi.mock("../../../../features/messaging/api", async (original) => ({
  ...(await original<typeof import("../../../../features/messaging/api")>()),
  fetchTemplates: data.fetchTemplates,
  saveTemplate: data.saveTemplate,
}));
vi.mock("../../../../features/resupply/api", async (original) => ({
  ...(await original<typeof import("../../../../features/resupply/api")>()),
  fetchPrograms: data.fetchPrograms,
  addProgram: data.addProgram,
}));
vi.mock("../../../../features/rules/api", async (original) => ({
  ...(await original<typeof import("../../../../features/rules/api")>()),
  fetchRuleSets: data.fetchRuleSets,
}));
vi.mock("../../../../features/compliance/api", async (original) => ({
  ...(await original<typeof import("../../../../features/compliance/api")>()),
  fetchDevices: data.fetchDevices,
}));

import { ApiError } from "../../../../lib/api";
import { showAdmin } from "../testing";
import { CampaignsPage } from "./CampaignsPage";
import { ComplianceRulePage, LongTermMonitoringPage } from "./CompliancePages";
import { TemplatesPage } from "./TemplatesPage";
import { TypeStatusPage } from "./TypeStatusPage";

vi.setConfig({ testTimeout: 30_000 });

beforeEach(() => {
  data.fetchPersonAccess.mockRejectedValue(new ApiError(403, "permission_denied", "no"));
  data.fetchBranches.mockResolvedValue([]);
  data.fetchRecords.mockImplementation((_tenant: string, owner: string, key: string) =>
    Promise.resolve({ list: { owner, key, label: key, unique: "", personal: false, fields: [] }, records: [] }),
  );
  data.putRecord.mockResolvedValue({});
});
afterEach(() => vi.clearAllMocks());

const genders = {
  owner: "contacts",
  key: "gender",
  label: "Gender",
  group: "",
  editable: true,
  origin: "built_in",
  note: "",
  changed: false,
  options: [{ code: "f", label: "Female", active: true }],
};
const orderStatus = { ...genders, owner: "orders", key: "order_status", label: "Order Status", options: [{ code: "open", label: "Open" }] };

describe("Type & Status", () => {
  it("lists types and statuses apart, and saves a new value", async () => {
    ops.getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet.mockResolvedValue({ lists: [genders, orderStatus] });
    ops.saveReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyPut.mockResolvedValue(genders);
    showAdmin(<TypeStatusPage />);
    const group = await screen.findByRole("button", { name: /Gender/ }, { timeout: 10_000 });
    expect(screen.queryByRole("button", { name: /Order Status/ })).toBeNull();
    fireEvent.click(group);
    expect(await screen.findByText("Female")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add Type" }));
    const dialog = screen.getByRole("dialog", { name: "Add Type" });
    fireEvent.change(within(dialog).getByLabelText(/Description/), { target: { value: "Non binary" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(ops.saveReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyPut).toHaveBeenCalledWith("t1", "contacts", "gender", {
        options: [
          { code: "f", label: "Female", active: true },
          { code: "non_binary", label: "Non binary", active: true },
        ],
      }),
    );
  });
});

describe("Outbound Template", () => {
  it("shows the text templates and saves a changed message", async () => {
    const template = {
      owner: "scheduling",
      key: "reminder",
      channel: "sms",
      label: "Appointment reminder",
      audience: "patient",
      purpose: "care",
      built_in: "Hi",
      body: "Hi {name}",
      version: 1,
      updated_at: "2026-11-01T10:00:00Z",
      fields: ["name"],
      field_labels: {},
      sample: {},
      limit: 320,
    };
    data.fetchTemplates.mockResolvedValue([template]);
    data.saveTemplate.mockResolvedValue(template);
    showAdmin(<TemplatesPage />);
    fireEvent.click(await screen.findByRole("tab", { name: "Text Message Template" }));
    fireEvent.click(await screen.findByText("Appointment reminder"));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/Message/), { target: { value: "Hello {name}" } });
    fireEvent.change(within(dialog).getByLabelText("Schedule Notification Time"), { target: { value: "09:30" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(data.saveTemplate).toHaveBeenCalledWith("t1", template, "Hello {name}"));
    await waitFor(() =>
      expect(data.putRecord).toHaveBeenCalledWith("t1", "messaging", "template_extras", undefined, {
        values: expect.objectContaining({ template: "scheduling/reminder/sms", schedule_time: "09:30" }),
      }),
    );
  });
});

describe("Type & Status: Additional Info", () => {
  it("keeps a status's additional info as its setup record", async () => {
    ops.getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet.mockResolvedValue({ lists: [genders, orderStatus] });
    ops.saveReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyPut.mockResolvedValue(orderStatus);
    showAdmin(<TypeStatusPage />);
    fireEvent.click(await screen.findByRole("tab", { name: "Status" }, { timeout: 10_000 }));
    fireEvent.click(await screen.findByRole("button", { name: /Order Status/ }));
    fireEvent.click(await screen.findByText("Open"));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Additional Info"), { target: { value: "New orders land here" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(data.putRecord).toHaveBeenCalledWith("t1", "reference", "status_info", undefined, {
        values: { status_ref: "orders/order_status/open", info: "New orders land here" },
      }),
    );
  });
});

describe("Campaign & Outreach", () => {
  it("lists campaigns and adds one", async () => {
    data.fetchPrograms.mockResolvedValue({
      rows: [{ id: "p1", name: "CPAP supplies", items: [], order_type: "", lead_days: 14, attempts: 3, attempt_gap_days: 2, not_now_days: 30, requires_policy: false, active: true, created_at: "2026-10-01T00:00:00Z", updated_at: "", source: "" }],
      total: 1,
    });
    data.addProgram.mockResolvedValue({});
    showAdmin(<CampaignsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "Campaign Configuration" }));
    expect(await screen.findByText("CPAP supplies")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add Campaign" }));
    fireEvent.change(screen.getByLabelText(/Campaign Name/), { target: { value: "Masks" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(data.addProgram).toHaveBeenCalledWith("t1", expect.objectContaining({ name: "Masks", lead_days: 14 })));
  });
});

describe("Compliance pages", () => {
  it("loads the compliance rules", async () => {
    data.fetchRuleSets.mockResolvedValue({
      rows: [{ id: "r1", owner: "compliance", kind: "usage", name: "Four hours a night", state: "approved", body: { hours: 4 } }],
      total: 1,
    });
    showAdmin(<ComplianceRulePage />);
    expect(await screen.findByText("Four hours a night")).toBeTruthy();
    expect(data.fetchRuleSets).toHaveBeenCalledWith("t1", expect.objectContaining({ owner: "compliance" }));
  });

  it("lists monitored patients", async () => {
    data.fetchDevices.mockResolvedValue({
      rows: [{ id: "d1", contact_id: "c1234567890", order_id: "o1", item_code: "E0601", branch_id: null, setup_on: "2026-11-01", status: "monitoring" }],
      total: 1,
    });
    showAdmin(<LongTermMonitoringPage />);
    expect(await screen.findByText("E0601")).toBeTruthy();
    expect(data.fetchDevices).toHaveBeenCalledWith("t1", expect.objectContaining({ status: "monitoring" }));
  });
});
