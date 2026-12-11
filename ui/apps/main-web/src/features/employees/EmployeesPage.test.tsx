import { ApiError } from "@connect/api-client";
import { ToastProvider } from "@connect/ui-web";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ fetchTeam: vi.fn(), hireEmployee: vi.fn(), cancelEmployee: vi.fn() }));
vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, ...api };
});
const navigate = vi.hoisted(() => vi.fn());
vi.mock("react-router", async (original) => {
  const actual = await original<typeof import("react-router")>();
  return { ...actual, useNavigate: () => navigate };
});
vi.mock("../../app/WorkspaceContext", () => ({
  useWorkspace: () => ({ tenant: { id: "t1", name: "Acme" }, canManage: true }),
}));

import type { Employee, Team } from "./api";
import { EmployeesPage } from "./EmployeesPage";

const SAM: Employee = {
  key: "outbound_sales",
  name: "Sam",
  role: "Outbound Sales",
  summary: "Finds and emails leads.",
  points: ["Writes emails"],
  notice: "",
  available: true,
  by_admin: false,
  monthly_price_cents: 0,
  trial_days: 0,
  can_hire: true,
  hired: false,
  status: "",
  next_charge_at: null,
};

function team(employee: Employee = SAM): Team {
  return {
    setup_complete: true,
    can_manage: true,
    complimentary: true,
    employees: [employee],
    card: null,
    card_form: { enabled: false, public_key: "", url: "" },
  };
}

function show() {
  render(
    <ToastProvider>
      <MemoryRouter>
        <EmployeesPage />
      </MemoryRouter>
    </ToastProvider>,
  );
}

afterEach(() => vi.clearAllMocks());

describe("EmployeesPage", () => {
  it("hires an AI employee, says so, and opens it", async () => {
    api.fetchTeam.mockResolvedValue(team());
    api.hireEmployee.mockResolvedValue({ hired: true, message: "", team: team({ ...SAM, hired: true }) });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Hire Sam" }));
    fireEvent.click(await screen.findByRole("button", { name: "Hire Sam" }));
    expect(await screen.findByText("Sam is hired.")).toBeTruthy();
    expect(navigate).toHaveBeenCalledWith("/app/sam");
  });

  it("says when hiring failed, without a button that could charge twice", async () => {
    api.fetchTeam.mockResolvedValue(team());
    api.hireEmployee.mockRejectedValue(new ApiError(503, "unavailable", "The server is busy."));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Hire Sam" }));
    fireEvent.click(await screen.findByRole("button", { name: "Hire Sam" }));
    expect(await screen.findByText(/Sam was not hired\. The server is busy/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(navigate).not.toHaveBeenCalled();
  });

  it("cancels an AI employee, and can try again when it fails", async () => {
    const hired = { ...SAM, hired: true, status: "active" as const };
    api.fetchTeam.mockResolvedValue(team(hired));
    api.cancelEmployee
      .mockRejectedValueOnce(new ApiError(503, "unavailable", "The server is busy."))
      .mockResolvedValueOnce(team());
    show();
    fireEvent.click(await screen.findByRole("button", { name: /^Cancel\s*Sam$/ }));
    fireEvent.click(screen.getByRole("button", { name: "Yes, cancel" }));
    expect(await screen.findByText(/Sam was not canceled\. The server is busy/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(api.cancelEmployee).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("Sam is canceled.")).toBeTruthy();
  });

  it("says inline when the AI employees don't load, and loads them again", async () => {
    api.fetchTeam
      .mockRejectedValueOnce(new ApiError(503, "unavailable", "The server is busy."))
      .mockResolvedValueOnce(team());
    show();
    expect(await screen.findByText(/Your AI employees didn't load\. The server is busy/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("button", { name: "Hire Sam" })).toBeTruthy();
  });

  it("lists only Sam, with a link to how Sam works", async () => {
    const other: Employee = { ...SAM, key: "other", name: "Someone", points: ["Does something"] };
    api.fetchTeam.mockResolvedValue({ ...team(), employees: [SAM, other] });
    show();
    const sam = await screen.findByRole("link", { name: "Find out how this works: Sam" });
    expect(sam.getAttribute("href")).toBe("/app/sam/how-it-works");
    expect(screen.getByRole("button", { name: "Hire Sam" })).toBeTruthy();
    expect(screen.queryByText("Someone")).toBeNull();
    expect(screen.getAllByRole("link", { name: /Find out how this works/ })).toHaveLength(1);
  });
});
