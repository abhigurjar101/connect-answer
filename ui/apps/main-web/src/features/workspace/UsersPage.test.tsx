import { ApiError } from "@connect/api-client";
import { ToastProvider } from "@connect/ui-web";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchPeople: vi.fn(),
  invitePerson: vi.fn(),
  changeMemberRole: vi.fn(),
  removeMember: vi.fn(),
  resendInvitation: vi.fn(),
  revokeInvitation: vi.fn(),
}));
vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, ...api };
});
vi.mock("../../app/WorkspaceContext", () => ({
  useWorkspace: () => ({ tenant: { id: "t1", name: "Acme" }, canManage: true }),
}));

import type { People } from "./api";
import { UsersPage } from "./UsersPage";

const PEOPLE: People = {
  members: [
    {
      user_id: "u2",
      email: "pat@example.com",
      full_name: "Pat Lee",
      role: "member",
      role_label: "Member",
      is_you: false,
    },
  ],
  invitations: [],
};

function show() {
  render(
    <ToastProvider>
      <MemoryRouter>
        <UsersPage />
      </MemoryRouter>
    </ToastProvider>,
  );
}

afterEach(() => vi.clearAllMocks());

describe("UsersPage", () => {
  it("sends an invitation and says who it went to", async () => {
    api.fetchPeople.mockResolvedValue(PEOPLE);
    api.invitePerson.mockResolvedValue(PEOPLE);
    show();
    fireEvent.change(await screen.findByLabelText("Email address"), { target: { value: "sam@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Send invitation" }));
    expect(await screen.findByText("Invitation sent to sam@example.com.")).toBeTruthy();
    expect((screen.getByLabelText("Email address") as HTMLInputElement).value).toBe("");
  });

  it("keeps the address when the invitation fails, and can try again", async () => {
    api.fetchPeople.mockResolvedValue(PEOPLE);
    api.invitePerson
      .mockRejectedValueOnce(new ApiError(409, "conflict", "This person is already a member."))
      .mockResolvedValueOnce(PEOPLE);
    show();
    fireEvent.change(await screen.findByLabelText("Email address"), { target: { value: "sam@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Send invitation" }));
    expect(
      await screen.findByText(/The invitation to sam@example\.com was not sent\. This person is already a member/),
    ).toBeTruthy();
    expect((screen.getByLabelText("Email address") as HTMLInputElement).value).toBe("sam@example.com");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(api.invitePerson).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("Invitation sent to sam@example.com.")).toBeTruthy();
  });

  it("changes a role and names the person and the new role", async () => {
    api.fetchPeople.mockResolvedValue(PEOPLE);
    api.changeMemberRole.mockResolvedValue(PEOPLE);
    show();
    fireEvent.change(await screen.findByLabelText("Role for Pat Lee"), { target: { value: "admin" } });
    expect(await screen.findByText("Pat Lee is now a Tenant Administrator.")).toBeTruthy();
    expect(api.changeMemberRole).toHaveBeenCalledWith("t1", "u2", "admin");
  });

  it("asks for an address next to the field", async () => {
    api.fetchPeople.mockResolvedValue(PEOPLE);
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Send invitation" }));
    expect(await screen.findByText("Enter the person's email address.")).toBeTruthy();
    expect(api.invitePerson).not.toHaveBeenCalled();
  });
});
