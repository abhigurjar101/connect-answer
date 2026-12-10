import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

const ops = vi.hoisted(() => ({
  getPreferencesApiV1MePreferencesGet: vi.fn(),
  savePreferencesApiV1MePreferencesPut: vi.fn(),
  saveOrganizationDefaultsApiV1MePreferencesOrganizationPut: vi.fn(),
}));
const data = vi.hoisted(() => ({
  fetchDeposits: vi.fn(),
  fetchDeposit: vi.fn(),
  addDeposit: vi.fn(),
  changeDeposit: vi.fn(),
  fetchPersonAccess: vi.fn(),
}));
vi.mock("@connect/api-contracts", () => ops);
vi.mock("../../../app/session", () => ({
  useSession: () => ({
    session: {
      user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
      tenants: [{ id: "t1", name: "Example Medical", role: "owner", lifecycle_status: "active" }],
    },
    signOut: vi.fn(),
  }),
}));
vi.mock("../../../features/billing/api", async (original) => ({
  ...(await original<typeof import("../../../features/billing/api")>()),
  fetchDeposits: data.fetchDeposits,
  fetchDeposit: data.fetchDeposit,
  addDeposit: data.addDeposit,
  changeDeposit: data.changeDeposit,
}));
vi.mock("../../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../../features/workspace/api")>()),
  fetchPersonAccess: data.fetchPersonAccess,
}));

import { ApiError } from "../../../lib/api";
import { classicRoute } from "../../routes";

const deposit = {
  id: "d1",
  number: "DEP-0001",
  deposited_on: "2026-12-01",
  status: "open",
  branch_id: null,
  note: "",
  created_at: "2026-12-01T10:00:00Z",
  closed_at: null,
  refunded_cents: 2_500,
  assigned_to: null,
  needed_on: null,
  cancel_order: false,
  reopened_by: null,
  reopened_at: null,
};

function show(path: string) {
  const router = createMemoryRouter([classicRoute(), { path: "/app/*", element: <p>New look home</p> }], { initialEntries: [path] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

function ready() {
  ops.getPreferencesApiV1MePreferencesGet.mockResolvedValue({
    preferences: [{ key: "ui", chosen: "classic", organization_default: null, effective: "classic" }],
    can_set_defaults: true,
  });
  data.fetchPersonAccess.mockRejectedValue(new ApiError(403, "permission_denied", "no"));
  data.fetchDeposits.mockResolvedValue({ rows: [deposit], total: 1 });
  data.fetchDeposit.mockResolvedValue({ deposit, remittances: [], total_cents: 12_500 });
}

beforeAll(async () => {
  await import("../../shell/ClassicLayout");
  await import("./Deposit");
}, 60_000);

afterEach(() => {
  vi.clearAllMocks();
});

describe("classic billing", () => {
  it("shows the Deposit Details page with its open deposits grid", async () => {
    ready();
    show("/classic/billing/billingDashboard/deposit");
    expect(await screen.findByRole("heading", { level: 1, name: "Deposit Details" }, { timeout: 10_000 })).toBeTruthy();
    expect(await screen.findByText("DEP-0001", undefined, { timeout: 10_000 })).toBeTruthy();
    expect(await screen.findByText("$125.00")).toBeTruthy();
    expect(screen.getByText("$25.00")).toBeTruthy();
    expect(screen.queryByText(/coming soon/i)).toBeNull();
    expect(screen.getByRole("tab", { name: "Open Deposits" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Closed Deposits" })).toBeTruthy();
  }, 30_000);

  it("saves a new deposit through the API", async () => {
    ready();
    data.addDeposit.mockResolvedValue(deposit);
    const router = show("/classic/billing/billingDashboard/deposit/new");
    const form = await screen.findByRole("region", { name: "Deposits" }, { timeout: 10_000 });
    fireEvent.change(within(form).getByLabelText(/Deposit Date/), { target: { value: "2026-12-02" } });
    fireEvent.change(within(form).getByLabelText(/Description/), { target: { value: "Morning mail" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(data.addDeposit).toHaveBeenCalledWith("t1", {
        deposited_on: "2026-12-02",
        branch_id: null,
        note: "Morning mail",
        assigned_to: null,
        needed_on: null,
        cancel_order: false,
      }),
    );
    await waitFor(() => expect(router.state.location.pathname).toBe("/classic/billing/billingDashboard/deposit/d1"));
  }, 30_000);

  it("changes an open deposit's needed date, description and cancel order flag", async () => {
    ready();
    data.changeDeposit.mockResolvedValue({ deposit, remittances: [], total_cents: 12_500 });
    show("/classic/billing/billingDashboard/deposit/d1");
    const form = await screen.findByRole("region", { name: "Deposits" }, { timeout: 10_000 });
    expect(within(form).getByLabelText(/Refund/)).toHaveProperty("value", "$25.00");
    fireEvent.change(within(form).getByLabelText(/Needed Date/), { target: { value: "2026-12-09" } });
    fireEvent.change(within(form).getByLabelText(/Description/), { target: { value: "Bank run" } });
    fireEvent.click(within(form).getByLabelText(/Cancel Order Deposit/));
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(data.changeDeposit).toHaveBeenCalledWith("t1", "d1", { note: "Bank run", assigned_to: null, needed_on: "2026-12-09", cancel_order: true }),
    );
  }, 30_000);
});
