import { ApiError } from "@connect/api-client";
import { ToastProvider } from "@connect/ui-web";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchBranches: vi.fn(),
  fetchProfile: vi.fn(),
  addBranch: vi.fn(),
  updateBranch: vi.fn(),
  deleteBranch: vi.fn(),
}));
vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, ...api };
});
vi.mock("../../app/WorkspaceContext", () => ({
  useWorkspace: () => ({ tenant: { id: "t1", name: "Acme" }, canManage: true }),
}));

import { emptyAddress, emptyBranchDetails, type Branch } from "./api";
import { BranchesPage } from "./BranchesPage";

const DOWNTOWN: Branch = {
  id: "b1",
  name: "Downtown",
  address: emptyAddress,
  phone: "",
  npi: "",
  ptan: "",
  taxonomy_code: "",
  time_zone: "",
  default_billing: false,
  tax_id_last4: "",
  active: true,
  bank_account_last4: "",
  details: emptyBranchDetails(),
};

function show() {
  render(
    <ToastProvider>
      <MemoryRouter>
        <BranchesPage />
      </MemoryRouter>
    </ToastProvider>,
  );
}

afterEach(() => vi.clearAllMocks());

describe("BranchesPage", () => {
  it("adds a branch and says so in a toast", async () => {
    api.fetchProfile.mockResolvedValue({ medical: false });
    api.fetchBranches.mockResolvedValueOnce([]).mockResolvedValueOnce([DOWNTOWN]);
    api.addBranch.mockResolvedValue(DOWNTOWN);
    show();
    expect(await screen.findByText("No branches yet.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Branch name"), { target: { value: "Downtown" } });
    fireEvent.click(screen.getByRole("button", { name: "Add branch" }));
    expect(await screen.findByText("Branch Downtown added.")).toBeTruthy();
    expect(await screen.findByText("Downtown", { selector: "strong" })).toBeTruthy();
    expect((screen.getByLabelText("Branch name") as HTMLInputElement).value).toBe("");
  });

  it("keeps what was typed when adding fails, and can try again", async () => {
    api.fetchProfile.mockResolvedValue({ medical: false });
    api.fetchBranches.mockResolvedValue([]);
    api.addBranch
      .mockRejectedValueOnce(new ApiError(503, "unavailable", "The server is busy."))
      .mockResolvedValueOnce(DOWNTOWN);
    show();
    fireEvent.change(await screen.findByLabelText("Branch name"), { target: { value: "Downtown" } });
    fireEvent.click(screen.getByRole("button", { name: "Add branch" }));
    expect(await screen.findByText(/Branch Downtown was not added\. The server is busy/)).toBeTruthy();
    expect((screen.getByLabelText("Branch name") as HTMLInputElement).value).toBe("Downtown");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Branch Downtown added.")).toBeTruthy();
    expect(api.addBranch).toHaveBeenCalledTimes(2);
  });

  it("asks for a name next to the field", async () => {
    api.fetchProfile.mockResolvedValue({ medical: false });
    api.fetchBranches.mockResolvedValue([]);
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Add branch" }));
    expect(await screen.findByText("Enter a name for the branch.")).toBeTruthy();
    expect(api.addBranch).not.toHaveBeenCalled();
  });

  it("says inline when the branches don't load, and loads them again", async () => {
    api.fetchProfile.mockResolvedValue({ medical: false });
    api.fetchBranches
      .mockRejectedValueOnce(new ApiError(503, "unavailable", "The server is busy."))
      .mockResolvedValueOnce([DOWNTOWN]);
    show();
    expect(await screen.findByText(/Your branches didn't load\. The server is busy/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(screen.getByText("Downtown", { selector: "strong" })).toBeTruthy());
  });
});
