import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

const bff = vi.hoisted(() => ({ startLogin: vi.fn(), rewriteApiPath: (path: string) => path }));
const calls = vi.hoisted(() => ({ resetPassword: vi.fn() }));
vi.mock("../../lib/api", async (original) => {
  const actual = await original<typeof import("../../lib/api")>();
  return { ...actual, bff };
});
vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, resetPassword: calls.resetPassword };
});

afterEach(() => {
  vi.clearAllMocks();
  window.sessionStorage.clear();
  window.localStorage.clear();
});

async function openLink(failWith?: { status: number; code: string }) {
  window.history.replaceState(null, "", "/reset-password#token=tok-123&org=CA-TEST0001");
  vi.resetModules();
  const { ApiError } = await import("../../lib/api");
  if (failWith) calls.resetPassword.mockRejectedValue(new ApiError(failWith.status, failWith.code, "This link is not valid."));
  const { ResetPasswordPage } = await import("./ResetPasswordPage");
  const router = createMemoryRouter([{ path: "/reset-password", element: <ResetPasswordPage /> }], {
    initialEntries: ["/reset-password"],
  });
  render(<RouterProvider router={router} />);
}

describe("ResetPasswordPage", () => {
  it("saves the new password, then starts a fresh sign-in with a notice", async () => {
    calls.resetPassword.mockResolvedValue(undefined);
    await openLink();
    expect(window.location.hash).toBe("");
    fireEvent.change(await screen.findByLabelText("New password"), { target: { value: "Brand-New-Pass-7" } });
    fireEvent.click(screen.getByRole("button", { name: "Save new password" }));
    await waitFor(() => expect(bff.startLogin).toHaveBeenCalledWith("/app"));
    expect(calls.resetPassword).toHaveBeenCalledWith("CA-TEST0001", "tok-123", "Brand-New-Pass-7");
    expect(window.sessionStorage.getItem("connect.login.notice")).toBe(
      "Your password is changed. Sign in with the new one.",
    );
    expect(window.localStorage.getItem("connect.organization")).toBe("CA-TEST0001");
  });

  it("offers a new link when this one was used or expired", async () => {
    await openLink({ status: 400, code: "invalid_token" });
    fireEvent.change(await screen.findByLabelText("New password"), { target: { value: "Brand-New-Pass-7" } });
    fireEvent.click(screen.getByRole("button", { name: "Save new password" }));
    expect(await screen.findByText(/isn't valid any more/)).toBeTruthy();
    expect(bff.startLogin).not.toHaveBeenCalled();
  });
});
