import { screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const data = vi.hoisted(() => ({ fetchPersonAccess: vi.fn() }));
vi.mock("../../../app/session", () => ({
  useSession: () => ({
    session: {
      user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
      tenants: [{ id: "t1", name: "Example Medical", role: "owner", lifecycle_status: "active" }],
    },
    signOut: vi.fn(),
  }),
}));
vi.mock("../../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../../features/workspace/api")>()),
  fetchPersonAccess: data.fetchPersonAccess,
}));

import { ApiError } from "../../../lib/api";
import { stubAccess } from "../patients-orders/shared/accessStub";
import { AdminDashboardPage } from "./AdminDashboardPage";
import { ADMIN_CARDS } from "./dashboard";
import adminModule from "./index";
import { showAdmin } from "./testing";

afterEach(() => {
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

describe("the classic Admin dashboard", () => {
  it("shows the old setup cards and their pages in the old order", async () => {
    data.fetchPersonAccess.mockRejectedValue(new ApiError(403, "permission_denied", "no"));
    showAdmin(<AdminDashboardPage />);
    const tenant = await screen.findByRole("region", { name: "Tenant Setup" });
    const links = within(tenant).getAllByRole("link").map((link) => link.textContent);
    expect(links).toEqual([
      "User & Permission",
      "Team Setup",
      "Branch Office",
      "Warehouse",
      "Order Type",
      "Doctor / Provider",
      "Facility Group",
      "Holiday",
    ]);
    for (const title of ["Super Admin Function", "Billing Setup", "General Setup", "Other Setup", "Business Intelligence", "Power BI Config"]) {
      expect(screen.getByRole("region", { name: title })).toBeTruthy();
    }
    expect(within(tenant).getByRole("link", { name: "Branch Office" }).getAttribute("href")).toBe(
      "/classic/admin/adminDashboard/branch-office",
    );
  });

  it("hides the pages the person is known to lack, and a card left empty", async () => {
    // `/auth/me/access` lists what the person holds; organization.people and reporting.see
    // are absent, so they are denied.
    const fetched = stubAccess({ power: "write" });
    showAdmin(<AdminDashboardPage />);
    await screen.findByRole("region", { name: "Super Admin Function" });
    await waitFor(() => expect(screen.queryByRole("link", { name: "User & Permission" })).toBeNull(), {
      timeout: 5000,
    });
    expect(fetched.mock.calls.some(([input]) => String(input).includes("/auth/me/access"))).toBe(true);
    // Every Tenant Setup and Power BI page needs a permission the snapshot does not hold.
    expect(screen.queryByRole("region", { name: "Tenant Setup" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Power BI Config" })).toBeNull();
    expect(screen.getByRole("link", { name: "Job" })).toBeTruthy();
  });

  it("registers every page the dashboard links to", () => {
    const paths = new Set(adminModule.pages.map((page) => page.path));
    expect(paths.has("/classic/profile")).toBe(true);
    expect(paths.has("/classic/support")).toBe(true);
    for (const card of ADMIN_CARDS) for (const link of card.links) expect(paths.has(link.to), link.to).toBe(true);
  });
});
