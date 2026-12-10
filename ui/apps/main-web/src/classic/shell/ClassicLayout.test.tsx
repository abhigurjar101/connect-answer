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
  fetchOrders: vi.fn(),
  fetchItems: vi.fn(),
  fetchTasks: vi.fn(),
  fetchPersonAccess: vi.fn(),
  role: "owner",
}));
vi.mock("@connect/api-contracts", () => ops);
vi.mock("../../app/session", () => ({
  useSession: () => ({
    session: {
      user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
      tenants: [{ id: "t1", name: "Example Medical", role: data.role, lifecycle_status: "active" }],
    },
    signOut: vi.fn(),
  }),
}));
vi.mock("../../features/orders/api", async (original) => ({
  ...(await original<typeof import("../../features/orders/api")>()),
  fetchOrders: data.fetchOrders,
}));
vi.mock("../../features/workqueue/api", async (original) => ({
  ...(await original<typeof import("../../features/workqueue/api")>()),
  fetchItems: data.fetchItems,
  fetchTasks: data.fetchTasks,
}));
vi.mock("../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../features/workspace/api")>()),
  fetchPersonAccess: data.fetchPersonAccess,
}));

import { ApiError } from "../../lib/api";
import { classicRoute } from "../routes";

const preferences = (effective: string) => ({
  preferences: [{ key: "ui", chosen: effective, organization_default: null, effective }],
  can_set_defaults: true,
});

function show(path: string) {
  const router = createMemoryRouter([classicRoute(), { path: "/app/*", element: <p>New look home</p> }], {
    initialEntries: [path],
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

function ready() {
  ops.getPreferencesApiV1MePreferencesGet.mockResolvedValue(preferences("classic"));
  data.fetchOrders.mockResolvedValue({ rows: [], total: 12 });
  data.fetchItems.mockResolvedValue({ rows: [], total: 3, counts: {} });
  data.fetchTasks.mockImplementation(async (_tenant: string, search: { view?: string }) =>
    search.view === "overdue"
      ? { rows: [], total: 1 }
      : {
          rows: [
            {
              id: "k1",
              title: "Call the patient back",
              record_type: "order",
              record_id: "o-1",
              status: "open",
              due_on: "2026-12-04",
              priority: "high",
              overdue: false,
              assigned_to: "u1",
              assigned_team_id: null,
              created_by: null,
              created_at: "",
              updated_at: "",
              done_at: null,
              done_by: null,
              source: "person",
            },
          ],
          total: 1,
        },
  );
  data.fetchPersonAccess.mockRejectedValue(new ApiError(403, "permission_denied", "no"));
}

// Load the lazy shell and home page once, so each test waits only for its data.
beforeAll(async () => {
  await import("./ClassicLayout");
  await import("./HomePage");
}, 60_000);

afterEach(() => {
  vi.clearAllMocks();
  data.role = "owner";
});

describe("the classic shell", () => {
  it("shows the old menu, the dashboard buckets and My Tasks", async () => {
    ready();
    show("/classic");
    const menu = await screen.findByRole("navigation", { name: "Main menu" }, { timeout: 10_000 });
    await screen.findByRole("heading", { level: 1, name: "Dashboard" }, { timeout: 10_000 });
    expect((await within(menu).findByRole("link", { name: "User" })).getAttribute("aria-current")).toBe("page");
    expect(within(menu).getByRole("link", { name: "Billing" })).toBeTruthy();
    expect(within(menu).getByRole("link", { name: "Admin" })).toBeTruthy();
    expect(within(menu).queryByRole("link", { name: "Patient Registration" })).toBeNull();

    expect(await screen.findByRole("heading", { level: 1, name: "Dashboard" })).toBeTruthy();
    expect(await screen.findByLabelText("Open Orders: 12")).toBeTruthy();
    expect(await screen.findByLabelText("Overdue Tasks: 1")).toBeTruthy();
    expect(await screen.findByText("Call the patient back")).toBeTruthy();
    expect(data.fetchTasks).toHaveBeenCalledWith("t1", expect.objectContaining({ view: "mine", status: "open" }));
    expect(screen.getByText(/ConnectAnswer\.com/)).toBeTruthy();
    expect(screen.getByRole("switch", { name: "New look" }).getAttribute("aria-checked")).toBe("false");
  });

  it("opens a module page with its title bar and breadcrumb, and a group from the menu", async () => {
    ready();
    show("/classic/billing/billingDashboard/deposit");
    expect(await screen.findByRole("heading", { level: 1, name: "Deposit Details" }, { timeout: 20_000 })).toBeTruthy();
    const crumbs = screen.getByRole("navigation", { name: "Breadcrumb" });
    expect(within(crumbs).getByRole("link", { name: "Billing" }).getAttribute("href")).toBe(
      "/classic/billing/billingDashboard",
    );

    const menu = screen.getByRole("navigation", { name: "Main menu" });
    fireEvent.click(within(menu).getByRole("button", { name: "Report" }));
    expect(within(menu).getByRole("link", { name: "Power BI Report" })).toBeTruthy();
  });

  it("hides Admin from a member, and switching the look opens the same page in the new UI", async () => {
    ready();
    data.role = "member";
    ops.savePreferencesApiV1MePreferencesPut.mockResolvedValue(preferences("new"));
    const router = show("/classic/billing/billingDashboard");
    const menu = await screen.findByRole("navigation", { name: "Main menu" }, { timeout: 10_000 });
    expect(within(menu).queryByRole("link", { name: "Admin" })).toBeNull();
    fireEvent.click(screen.getByRole("switch", { name: "New look" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/app/claims"));
  });

  it("hides menu items the person's permission sheet denies", async () => {
    ready();
    data.fetchPersonAccess.mockResolvedValue({
      features: [
        {
          code: "billing",
          name: "Billing",
          functionalities: [{ code: "billing.see", name: "", from_role: "deny", on_person: null, effective: "deny" }],
        },
      ],
    });
    show("/classic/dashboard/user");
    const menu = await screen.findByRole("navigation", { name: "Main menu" }, { timeout: 10_000 });
    await waitFor(() => expect(within(menu).queryByRole("link", { name: "Billing" })).toBeNull());
    // Not in the sheet at all counts as denied once the sheet is known.
    expect(within(menu).queryByRole("link", { name: "Inventory" })).toBeNull();
    expect(within(menu).getByRole("link", { name: "Care Navigator" })).toBeTruthy();
  });
});
