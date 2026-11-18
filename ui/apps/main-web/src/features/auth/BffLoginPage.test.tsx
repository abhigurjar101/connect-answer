import { createCookieSessionAdapter, SessionStore } from "@connect/auth-core";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SessionProvider, type Session } from "../../app/session";

const bff = vi.hoisted(() => ({
  startLogin: vi.fn(),
  submitLogin: vi.fn(),
  rewriteApiPath: (path: string) => path,
}));
vi.mock("../../lib/api", async (original) => {
  const actual = await original<typeof import("../../lib/api")>();
  return { ...actual, bff };
});

import { BffLoginPage } from "./BffLoginPage";

const assign = vi.fn();
Object.defineProperty(window, "location", {
  configurable: true,
  value: { ...window.location, assign },
});

afterEach(() => {
  vi.clearAllMocks();
});

function renderAt(entry: string | { pathname: string; search?: string; state?: unknown }, signedIn = false) {
  const store = new SessionStore<Session>(
    createCookieSessionAdapter<Session>({
      fetchSession: async () =>
        signedIn ? { user: { id: "u", email: "a@b.co", full_name: "A" }, tenants: [] } : null,
      signOut: async () => undefined,
    }),
  );
  const router = createMemoryRouter(
    [
      { path: "/login", element: <BffLoginPage /> },
      { path: "/app/*", element: <h1>Workspace</h1> },
    ],
    { initialEntries: [entry] },
  );
  render(
    <SessionProvider store={store}>
      <RouterProvider router={router} />
    </SessionProvider>,
  );
  return router;
}

const challenge = `?login_challenge=${"c".repeat(2000)}`;

async function fillAndSubmit() {
  fireEvent.change(await screen.findByLabelText("Business email"), { target: { value: "a@b.co" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "pw" } });
  fireEvent.click(screen.getByRole("button", { name: /Sign in|Continue/ }));
}

describe("BffLoginPage", () => {
  it("starts the BFF flow with return_to when nobody is signed in", async () => {
    renderAt({ pathname: "/login", state: { from: "/app/users?tab=1" } });
    await waitFor(() => expect(bff.startLogin).toHaveBeenCalledWith("/app/users?tab=1"));
  });

  it("goes straight to the workspace when the BFF session is live", async () => {
    const router = renderAt("/login", true);
    await waitFor(() => expect(router.state.location.pathname).toBe("/app"));
    expect(bff.startLogin).not.toHaveBeenCalled();
  });

  it("shows a generic message and does not loop after ?error=signin_failed", async () => {
    renderAt("/login?error=signin_failed");
    expect(await screen.findByText("Sign-in did not complete. Try again.")).toBeTruthy();
    expect(bff.startLogin).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(bff.startLogin).toHaveBeenCalledWith("/app");
  });

  it("answers the login challenge and follows redirect_to", async () => {
    bff.submitLogin.mockResolvedValueOnce({ kind: "redirect", redirectTo: "http://hydra.test/next" });
    renderAt(`/login${challenge}`);
    await fillAndSubmit();
    await waitFor(() => expect(assign).toHaveBeenCalledWith("http://hydra.test/next"));
    expect(bff.submitLogin).toHaveBeenCalledWith({
      loginChallenge: "c".repeat(2000),
      email: "a@b.co",
      password: "pw",
      tenantKey: undefined,
    });
  });

  it("lets the person choose a workspace on 409, then sends tenant_key", async () => {
    bff.submitLogin
      .mockResolvedValueOnce({
        kind: "choose_tenant",
        tenants: [
          { key: "acme", name: "Acme DME" },
          { key: "birch", name: "Birch Sleep" },
        ],
      })
      .mockResolvedValueOnce({ kind: "redirect", redirectTo: "/next" });
    renderAt(`/login${challenge}`);
    await fillAndSubmit();
    fireEvent.change(await screen.findByLabelText("Workspace"), { target: { value: "birch" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() => expect(bff.submitLogin).toHaveBeenCalledTimes(2));
    expect(bff.submitLogin.mock.calls[1]?.[0]).toMatchObject({ tenantKey: "birch" });
  });

  it.each([
    [401, "bad_credentials", "That email and password don't match. Try again."],
    [429, "throttled", "Too many attempts. Wait a minute, then try again."],
    [403, "workspace_not_ready", "Your workspace is not ready yet."],
  ])("explains a %s answer", async (status, code, shown) => {
    bff.submitLogin.mockResolvedValueOnce({
      kind: "error",
      status,
      code,
      message: "Your workspace is not ready yet.",
    });
    renderAt(`/login${challenge}`);
    await fillAndSubmit();
    expect(await screen.findByText(shown)).toBeTruthy();
  });
});
