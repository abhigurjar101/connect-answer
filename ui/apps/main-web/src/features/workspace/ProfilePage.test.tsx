import { ApiError } from "@connect/api-client";
import { ToastProvider } from "@connect/ui-web";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ fetchProfile: vi.fn(), saveProfile: vi.fn() }));
vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, ...api };
});
// The default look has its own tests (app/uiMode).
vi.mock("../../app/uiMode/OrganizationLook", () => ({ OrganizationLook: () => null }));
vi.mock("../../app/WorkspaceContext", () => ({
  useWorkspace: () => ({ tenant: { id: "t1", name: "Acme" }, canManage: true }),
}));

import { emptyAddress, type Profile } from "./api";
import { ProfilePage } from "./ProfilePage";

const DRAFT: Profile = {
  legal_name: "",
  tax_id: "",
  npi: "",
  address: emptyAddress,
  go_live_date: null,
  complete: false,
  medical: false,
} as Profile;

function show() {
  render(
    <ToastProvider>
      <MemoryRouter>
        <ProfilePage />
      </MemoryRouter>
    </ToastProvider>,
  );
}

afterEach(() => vi.clearAllMocks());

describe("ProfilePage", () => {
  it("saves a draft and says what is still missing in a toast", async () => {
    api.fetchProfile.mockResolvedValue(DRAFT);
    api.saveProfile.mockResolvedValue({ ...DRAFT, legal_name: "Acme Supply" });
    show();
    fireEvent.change(await screen.findByLabelText("Business name"), { target: { value: "Acme Supply" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/Organization profile draft saved\. Add the business name/)).toBeTruthy();
  });

  it("keeps what was typed when saving fails, and can try again", async () => {
    api.fetchProfile.mockResolvedValue(DRAFT);
    api.saveProfile
      .mockRejectedValueOnce(new ApiError(503, "unavailable", "The server is busy."))
      .mockResolvedValueOnce({ ...DRAFT, legal_name: "Acme Supply" });
    show();
    fireEvent.change(await screen.findByLabelText("Business name"), { target: { value: "Acme Supply" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/The organization profile was not saved\. The server is busy/)).toBeTruthy();
    expect((screen.getByLabelText("Business name") as HTMLInputElement).value).toBe("Acme Supply");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText(/Organization profile draft saved/)).toBeTruthy();
    expect(api.saveProfile).toHaveBeenLastCalledWith("t1", expect.objectContaining({ legal_name: "Acme Supply" }));
  });

  it("says inline when the profile doesn't load, and loads it again", async () => {
    api.fetchProfile
      .mockRejectedValueOnce(new ApiError(503, "unavailable", "The server is busy."))
      .mockResolvedValueOnce(DRAFT);
    show();
    expect(await screen.findByText(/Your organization profile didn't load/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByLabelText("Business name")).toBeTruthy();
  });
});
