import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const ops = vi.hoisted(() => ({
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet: vi.fn(),
  saveReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyPut: vi.fn(),
}));
const orders = vi.hoisted(() => ({ fetchCheckSettings: vi.fn(), fetchApprovalTypes: vi.fn(), fetchFormTemplates: vi.fn() }));
const types = vi.hoisted(() => ({
  fetchTypeSetup: vi.fn(),
  saveTypeSetup: vi.fn(),
  fetchOrderTypes: vi.fn(),
  saveOrderType: vi.fn(),
  cloneOrderType: vi.fn(),
  fetchTypeLines: vi.fn(),
  saveTypeLines: vi.fn(),
  fetchDeviceFields: vi.fn(),
  saveDeviceFields: vi.fn(),
  fetchTypeDiagnoses: vi.fn(),
  saveTypeDiagnoses: vi.fn(),
  searchIcd: vi.fn(),
  fetchTypeTemplates: vi.fn(),
  addTypeTemplate: vi.fn(),
  setTypeTemplateActive: vi.fn(),
}));
const desk = vi.hoisted(() => ({ fetchBuckets: vi.fn() }));
const resupply = vi.hoisted(() => ({ fetchQuestionSets: vi.fn(), saveQuestionSet: vi.fn() }));
const people = vi.hoisted(() => ({ activeMembers: vi.fn() }));
const ws = vi.hoisted(() => ({ fetchPersonAccess: vi.fn() }));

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
vi.mock("../../../../features/orders/api", async (original) => ({
  ...(await original<typeof import("../../../../features/orders/api")>()),
  ...orders,
}));
vi.mock("../../../../features/orders/orderTypesApi", async (original) => ({
  ...(await original<typeof import("../../../../features/orders/orderTypesApi")>()),
  ...types,
}));
vi.mock("../../../../features/orders/deskApi", async (original) => ({
  ...(await original<typeof import("../../../../features/orders/deskApi")>()),
  ...desk,
}));
vi.mock("../../../../features/resupply/api", async (original) => ({
  ...(await original<typeof import("../../../../features/resupply/api")>()),
  ...resupply,
}));
vi.mock("../../../../features/workspace/people", async (original) => ({
  ...(await original<typeof import("../../../../features/workspace/people")>()),
  ...people,
}));

import { EMPTY_SETUP } from "../../../../features/orders/orderTypesApi";
import { ApiError } from "../../../../lib/api";
import { showAdmin } from "../testing";
import { OrderTypesPage } from "./OrderTypesPage";

const BASE = "/classic/admin/adminDashboard";
const LIST = { owner: "orders", key: "order_type", label: "Order type", group: "", editable: true, origin: "", note: "", changed: false };
const RECORD = {
  code: "cpap",
  label: "CPAP",
  active: true,
  description: "",
  position: 0,
  parent_code: "",
  sub_types: [],
  delivery_type: "",
  delivery_label: "Not set",
  diagnosis_rule: "warn",
  packages: [],
  ship_signature: "",
  approval_required: true,
  updated_at: null,
};

vi.setConfig({ testTimeout: 30_000 });

beforeEach(() => {
  ws.fetchPersonAccess.mockRejectedValue(new ApiError(403, "permission_denied", "no"));
  ops.getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet.mockResolvedValue({
    lists: [
      { ...LIST, options: [{ code: "cpap", label: "CPAP", active: true }] },
      { ...LIST, key: "order_tag", label: "Order type tag", options: [{ code: "RUSH", label: "Rush", active: true }] },
      { ...LIST, key: "order_bucket_type", label: "Order bucket type", options: [] },
    ],
  });
  ops.saveReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyPut.mockResolvedValue({});
  orders.fetchCheckSettings.mockResolvedValue({ checks: [{ key: "insurance", label: "Insurance on file", available: true, insurance: true, takes_kinds: false }], settings: [] });
  orders.fetchApprovalTypes.mockResolvedValue(["cpap"]);
  orders.fetchFormTemplates.mockResolvedValue({ kinds: [], templates: [] });
  types.fetchTypeSetup.mockResolvedValue({ ...EMPTY_SETUP, legacy_id: "L-1", updated_at: "2026-12-01T00:00:00Z" });
  types.saveTypeSetup.mockImplementation((_t: string, _c: string, value: object) => Promise.resolve(value));
  types.fetchOrderTypes.mockResolvedValue([RECORD]);
  types.fetchTypeLines.mockResolvedValue([
    { code: "E0601", quantity: 1, branch_id: null, price_type: "", modifiers: [], setup_minutes: 90, main: true, vendor_product_id: "V-9" },
  ]);
  types.saveTypeLines.mockResolvedValue([]);
  types.fetchDeviceFields.mockResolvedValue([
    { key: "pressure", label: "Pressure", kind: "number", unit: "cm H2O", choices: [], active: true, default_value: "10", required_on_save: true },
  ]);
  types.fetchTypeDiagnoses.mockResolvedValue({ codes: ["G47.33"], rule: "warn" });
  types.fetchTypeTemplates.mockResolvedValue([{ id: "d1", order_type: "cpap", title: "Delivery ticket", document_id: "x", document_kind: "OFRM", active: true, created_at: null }]);
  desk.fetchBuckets.mockResolvedValue([{ id: "bk1", name: "New CPAP", filters: {}, position: 0, count: 0, updated_at: "" }]);
  resupply.fetchQuestionSets.mockResolvedValue([
    { id: "s1", name: "Mask check", codes: [], payer_id: "", order_types: [], questions: [{ key: "fits", text: "Does the mask fit?", kind: "yes_no" }], active: true, created_at: "", updated_at: "" },
  ]);
  resupply.saveQuestionSet.mockResolvedValue({});
  people.activeMembers.mockResolvedValue([{ user_id: "u1", full_name: "Avery Example", email: "avery@example.test" }]);
});
afterEach(() => vi.clearAllMocks());

describe("Order Type", () => {
  it("lists the order types and adds one to the list", async () => {
    showAdmin(<OrderTypesPage />, { path: `${BASE}/ordertypes` });
    expect(await screen.findByRole("heading", { name: "CPAP" })).toBeTruthy();
    expect(await screen.findByLabelText("Run Insurance on file")).toBeTruthy();
    expect(((await screen.findByLabelText(/Order Approval Enabled/)) as HTMLInputElement).checked).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Add Order Type" }));
    fireEvent.change(screen.getByLabelText(/^Description/), { target: { value: "Oxygen Rental" } });
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(ops.saveReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyPut).toHaveBeenCalledWith("t1", "orders", "order_type", {
        options: [
          { code: "cpap", label: "CPAP", active: true },
          { code: "oxygen_rental", label: "Oxygen Rental", active: true },
        ],
      }),
    );
    expect(types.saveTypeSetup).not.toHaveBeenCalled();
    expect(screen.queryByText("Coming soon")).toBeNull();
  });

  it("shows the type's setup and saves the order config", async () => {
    showAdmin(<OrderTypesPage />, { path: `${BASE}/ordertypes` });
    const legacy = (await screen.findByLabelText(/^Legacy ID/)) as HTMLInputElement;
    expect(legacy.value).toBe("L-1");
    expect(await screen.findByText("V-9")).toBeTruthy();
    expect(screen.getByText("01:30")).toBeTruthy();
    expect(await screen.findByText("cm H2O")).toBeTruthy();
    expect(await screen.findByText("G47.33")).toBeTruthy();
    expect(await screen.findByText("Delivery ticket")).toBeTruthy();
    expect(await screen.findByText("Does the mask fit?")).toBeTruthy();
    fireEvent.change(legacy, { target: { value: "L-2" } });
    fireEvent.click(screen.getByLabelText("Skip Insurance Claim"));
    fireEvent.change(screen.getByLabelText(/^Appointment Duration/), { target: { value: "45" } });
    fireEvent.click(screen.getByRole("button", { name: "Save Order Config" }));
    await waitFor(() =>
      expect(types.saveTypeSetup).toHaveBeenCalledWith(
        "t1",
        "cpap",
        expect.objectContaining({ legacy_id: "L-2", skip_insurance_claim: true, appointment_minutes: 45 }),
      ),
    );
  });

  it("saves the shipping package and declared value", async () => {
    types.saveOrderType.mockResolvedValue(RECORD);
    showAdmin(<OrderTypesPage />, { path: `${BASE}/ordertypes` });
    fireEvent.change(await screen.findByLabelText(/^Weight \(lbs\)/), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText(/^Monetary Value/), { target: { value: "150" } });
    fireEvent.click(screen.getByRole("button", { name: "Save Shipping Config" }));
    await waitFor(() =>
      expect(types.saveOrderType).toHaveBeenCalledWith("t1", "cpap", expect.objectContaining({ packages: [{ weight_grams: 907, length_mm: 0, width_mm: 0, height_mm: 0 }] })),
    );
    await waitFor(() => expect(types.saveTypeSetup).toHaveBeenCalledWith("t1", "cpap", expect.objectContaining({ declared_value_cents: 15000 })));
  });

  it("clones a type", async () => {
    types.cloneOrderType.mockResolvedValue({ ...RECORD, code: "CPAP_COPY", label: "CPAP (copy)" });
    showAdmin(<OrderTypesPage />, { path: `${BASE}/ordertypes` });
    await screen.findByRole("heading", { name: "CPAP" });
    fireEvent.click(screen.getByRole("button", { name: "Clone Order Type" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(types.cloneOrderType).toHaveBeenCalledWith("t1", "cpap", "CPAP_COPY", "CPAP (copy)"));
  });

  it("adds a resupply question to the type's own set", async () => {
    showAdmin(<OrderTypesPage />, { path: `${BASE}/ordertypes` });
    await screen.findByText("Does the mask fit?");
    fireEvent.click(screen.getByRole("button", { name: "Add Question" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/^Question/), { target: { value: "Any leaks?" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(resupply.saveQuestionSet).toHaveBeenCalledWith(
        "t1",
        expect.objectContaining({ name: "CPAP questions", order_types: ["cpap"], questions: [expect.objectContaining({ key: "any_leaks", text: "Any leaks?" })] }),
      ),
    );
  });

  it("adds an AI config", async () => {
    showAdmin(<OrderTypesPage />, { path: `${BASE}/ordertypes` });
    fireEvent.click(await screen.findByRole("tab", { name: "AI Config" }));
    fireEvent.click(await screen.findByRole("button", { name: "Add AI Config" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/^Config Name/), { target: { value: "CPAP qualify" } });
    fireEvent.change(within(dialog).getByLabelText(/^Minimum Qualification/), { target: { value: "80" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(types.saveTypeSetup).toHaveBeenCalledWith(
        "t1",
        "cpap",
        expect.objectContaining({ ai_configs: [expect.objectContaining({ name: "CPAP qualify", minimum_percent: 80, id: null })] }),
      ),
    );
  });
});
