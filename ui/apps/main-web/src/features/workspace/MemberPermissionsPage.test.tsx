import { ApiError } from "@connect/api-client";
import { ToastProvider } from "@connect/ui-web";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { PersonAccess } from "./api";

const api = vi.hoisted(() => ({
  fetchPersonAccess: vi.fn(),
  setPersonLevel: vi.fn(),
}));
vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, ...api };
});

const workspace = vi.hoisted(() => ({ canManage: true }));
vi.mock("../../app/WorkspaceContext", () => ({
  useWorkspace: () => ({
    tenant: { id: "t1", name: "Acme", role: "owner" },
    tenants: [],
    select: () => undefined,
    canManage: workspace.canManage,
  }),
}));

import { MemberPermissionsPage } from "./MemberPermissionsPage";

function access(overrides: Partial<PersonAccess> = {}): PersonAccess {
  return {
    user_id: "u2",
    email: "pat@example.com",
    full_name: "Pat Lee",
    role: "member",
    role_label: "Member",
    locked: "",
    features: [
      {
        code: "organization",
        name: "Organization",
        functionalities: [
          {
            code: "organization.setup",
            name: "Setup checklist",
            from_role: "read",
            on_person: null,
            effective: "read",
          },
          {
            code: "organization.people",
            name: "People",
            from_role: "deny",
            on_person: null,
            effective: "deny",
          },
        ],
      },
    ],
    ...overrides,
  };
}

function renderPage() {
  const router = createMemoryRouter(
    [{ path: "/app/users/:userId/permissions", element: <MemberPermissionsPage /> }],
    { initialEntries: ["/app/users/u2/permissions"] },
  );
  render(
    <ToastProvider>
      <RouterProvider router={router} />
    </ToastProvider>,
  );
}

afterEach(() => {
  vi.clearAllMocks();
  workspace.canManage = true;
});

describe("MemberPermissionsPage", () => {
  it("shows what the role gives and the result for each area", async () => {
    api.fetchPersonAccess.mockResolvedValue(access());
    renderPage();
    expect(await screen.findByRole("heading", { name: "Permissions for Pat Lee" })).toBeTruthy();
    expect(api.fetchPersonAccess).toHaveBeenCalledWith("t1", "u2");
    const setup = screen.getByLabelText("Setup checklist") as HTMLSelectElement;
    expect(setup.value).toBe("");
    expect(screen.getAllByText("Can see")).toHaveLength(2);
  });

  it("sets a deny, and goes back to the role", async () => {
    api.fetchPersonAccess.mockResolvedValue(access());
    const denied = access();
    denied.features[0]!.functionalities[0] = {
      ...denied.features[0]!.functionalities[0]!,
      on_person: "deny",
      effective: "deny",
    };
    api.setPersonLevel.mockResolvedValueOnce(denied).mockResolvedValueOnce(access());
    renderPage();
    fireEvent.change(await screen.findByLabelText("Setup checklist"), {
      target: { value: "deny" },
    });
    await waitFor(() =>
      expect(api.setPersonLevel).toHaveBeenCalledWith("t1", "u2", "organization.setup", "deny"),
    );
    expect(await screen.findByText("Setup checklist for Pat Lee saved.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Setup checklist"), { target: { value: "" } });
    await waitFor(() =>
      expect(api.setPersonLevel).toHaveBeenLastCalledWith("t1", "u2", "organization.setup", null),
    );
    expect(
      await screen.findByText("Setup checklist for Pat Lee is back to what the role gives."),
    ).toBeTruthy();
  });

  it("cannot allow what the role denies", async () => {
    api.fetchPersonAccess.mockResolvedValue(access());
    renderPage();
    const people = (await screen.findByLabelText("People")) as HTMLSelectElement;
    const allowed = Array.from(people.options).filter((option) => !option.disabled);
    expect(allowed.map((option) => option.value)).toEqual(["", "deny"]);
    expect(screen.getByText("The role denies this. Change the role to give it.")).toBeTruthy();
  });

  it("explains why the owner or yourself cannot be changed", async () => {
    api.fetchPersonAccess.mockResolvedValue(access({ locked: "The owner always has full access." }));
    renderPage();
    expect(await screen.findByText("The owner always has full access.")).toBeTruthy();
    expect((screen.getByLabelText("Setup checklist") as HTMLSelectElement).disabled).toBe(true);
  });

  it("shows the API's refusal in a toast that can try again", async () => {
    api.fetchPersonAccess.mockResolvedValue(access());
    api.setPersonLevel
      .mockRejectedValueOnce(new ApiError(403, "forbidden", "Only a tenant administrator can do this."))
      .mockResolvedValueOnce(access());
    renderPage();
    fireEvent.change(await screen.findByLabelText("Setup checklist"), {
      target: { value: "write" },
    });
    expect(
      await screen.findByText(/Setup checklist for Pat Lee was not changed. Only a tenant administrator/),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(api.setPersonLevel).toHaveBeenCalledTimes(2));
    expect(api.setPersonLevel).toHaveBeenLastCalledWith("t1", "u2", "organization.setup", "write");
  });

  it("says inline when the permissions don't load, and loads them again", async () => {
    api.fetchPersonAccess
      .mockRejectedValueOnce(new ApiError(503, "unavailable", "The server is busy."))
      .mockResolvedValueOnce(access());
    renderPage();
    expect(await screen.findByText(/These permissions didn't load. The server is busy/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Permissions for Pat Lee" })).toBeTruthy();
  });

  it("is for administrators only", async () => {
    workspace.canManage = false;
    renderPage();
    expect(
      await screen.findByText("Only a tenant administrator can see and change permissions."),
    ).toBeTruthy();
    expect(api.fetchPersonAccess).not.toHaveBeenCalled();
  });
});
