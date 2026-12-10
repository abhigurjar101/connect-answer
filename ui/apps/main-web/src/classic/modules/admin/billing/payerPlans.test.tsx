import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const plans = vi.hoisted(() => ({ fetchPayerPlans: vi.fn(), addPayerPlan: vi.fn(), changePayerPlan: vi.fn() }));
const types = vi.hoisted(() => ({ fetchTypeProfile: vi.fn(), saveTypeProfile: vi.fn() }));
const ws = vi.hoisted(() => ({ fetchPersonAccess: vi.fn() }));

vi.mock("../../../../app/session", () => ({
  useSession: () => ({
    session: {
      user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
      tenants: [{ id: "t1", name: "Example Medical", role: "owner", lifecycle_status: "active" }],
    },
    signOut: vi.fn(),
  }),
}));
vi.mock("../../../../features/workspace/api", async (original) => ({ ...(await original<typeof import("../../../../features/workspace/api")>()), ...ws }));
vi.mock("../../../../features/coverage/plansApi", async (original) => ({ ...(await original<typeof import("../../../../features/coverage/plansApi")>()), ...plans }));
vi.mock("../../../../features/orders/orderTypesApi", async (original) => ({ ...(await original<typeof import("../../../../features/orders/orderTypesApi")>()), ...types }));

import type { Payer } from "../../../../features/coverage/api";
import { ApiError } from "../../../../lib/api";
import { TypeProfileCard } from "../tenant/OrderTypeDetail";
import { showAdmin } from "../testing";
import { PayerPlansTab } from "./PayerPlansTab";

/** Synthetic payers, codes and types only. */
const base = {
  payer_id: "SHP01",
  name: "",
  plan_id: null,
  plan_type: "",
  administrator: "",
  employer: "",
  network: "",
  notes: "",
  active: true,
  source: "person",
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
};
const GOLD = { ...base, id: "p1", kind: "plan", kind_label: "Plan", code: "GOLD 1", name: "Gold" };
const PAYER = { payer_id: "SHP01", name: "Sample Health Plan" } as Payer;

beforeEach(() => {
  ws.fetchPersonAccess.mockRejectedValue(new ApiError(403, "permission_denied", "no"));
  plans.fetchPayerPlans.mockResolvedValue([GOLD]);
  plans.addPayerPlan.mockResolvedValue(GOLD);
  plans.changePayerPlan.mockResolvedValue(GOLD);
  types.fetchTypeProfile.mockResolvedValue({
    code: "cpap",
    urgency: "",
    service_kind: "",
    service_kind_label: "",
    effective_from: null,
    effective_to: null,
    claim_route: "",
    claim_routes: [],
    in_effect: true,
    updated_at: null,
  });
  types.saveTypeProfile.mockImplementation((_t: string, code: string, input: object) => Promise.resolve({ code, ...input }));
});
afterEach(() => vi.clearAllMocks());

describe("Insurance Provider plans and groups (classic)", () => {
  it("lists the plans and adds an employer group under one", async () => {
    showAdmin(<PayerPlansTab payer={PAYER} />);
    const grid = await screen.findByRole("region", { name: "Plans" });
    expect(await within(grid).findByText("GOLD 1")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add Group" }));
    const dialog = await screen.findByRole("dialog", { name: "Employer Group" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(await within(dialog).findByText("Group Number is Required")).toBeTruthy();
    fireEvent.change(within(dialog).getByLabelText(/Group Number/), { target: { value: "G-1" } });
    fireEvent.change(within(dialog).getByLabelText("Plan"), { target: { value: "p1" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(plans.addPayerPlan).toHaveBeenCalled());
    expect(plans.addPayerPlan.mock.calls[0]?.slice(1, 3)).toEqual(["SHP01", "group"]);
    expect(plans.addPayerPlan.mock.calls[0]?.[3]).toMatchObject({ code: "G-1", plan_id: "p1" });
  });

  it("switches a plan off", async () => {
    showAdmin(<PayerPlansTab payer={PAYER} />);
    fireEvent.click(await screen.findByRole("button", { name: "Switch Off" }));
    await waitFor(() => expect(plans.changePayerPlan).toHaveBeenCalled());
    expect(plans.changePayerPlan.mock.calls[0]?.[2]).toMatchObject({ active: false });
  });
});

describe("Order Type Profile (classic)", () => {
  it("saves urgency, kind and claim route, and refuses an end before the start", async () => {
    showAdmin(<TypeProfileCard orderType="cpap" />);
    const card = await screen.findByRole("region", { name: "Order Type Profile" });
    fireEvent.change(await within(card).findByLabelText("Urgency"), { target: { value: "urgent" } });
    fireEvent.change(within(card).getByLabelText("Service or Equipment"), { target: { value: "service" } });
    fireEvent.change(within(card).getByLabelText("Claim Route"), { target: { value: "portal" } });
    fireEvent.change(within(card).getByLabelText("Effective From"), { target: { value: "2027-02-01" } });
    fireEvent.change(within(card).getByLabelText("Effective To"), { target: { value: "2027-01-01" } });
    fireEvent.click(within(card).getByRole("button", { name: "Save Profile" }));
    expect(await within(card).findByText(/end date is on or after/)).toBeTruthy();
    expect(types.saveTypeProfile).not.toHaveBeenCalled();
    fireEvent.change(within(card).getByLabelText("Effective To"), { target: { value: "" } });
    fireEvent.click(within(card).getByRole("button", { name: "Save Profile" }));
    await waitFor(() => expect(types.saveTypeProfile).toHaveBeenCalled());
    expect(types.saveTypeProfile.mock.calls[0]?.slice(1)).toEqual(["cpap", { urgency: "urgent", service_kind: "service", effective_from: "2027-02-01", effective_to: null, claim_route: "portal" }]);
  });
});
