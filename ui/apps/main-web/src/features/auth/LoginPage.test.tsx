import { createCookieSessionAdapter, SessionStore } from "@connect/auth-core";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { SessionProvider, type Session } from "../../app/session";

const signIn = vi.fn();
vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, signIn: (input: unknown) => signIn(input) };
});

import { CookieLoginPage as LoginPage } from "./LoginPage";

const session: Session = {
  user: { id: "u1", email: "owner@example.test", full_name: "Owner" },
  tenants: [],
};

function renderLogin() {
  const store = new SessionStore<Session>(
    createCookieSessionAdapter<Session>({
      fetchSession: async () => null,
      signOut: async () => undefined,
    }),
  );
  const router = createMemoryRouter(
    [
      { path: "/login", element: <LoginPage /> },
      { path: "/app/*", element: <h1>Workspace</h1> },
    ],
    { initialEntries: [{ pathname: "/login", state: { from: "/app/users?tab=1" } }] },
  );
  render(
    <SessionProvider store={store}>
      <RouterProvider router={router} />
    </SessionProvider>,
  );
  return router;
}

describe("LoginPage (cookie fallback)", () => {
  it("checks the form with the shared Zod schema before calling the API", async () => {
    renderLogin();
    fireEvent.click(await screen.findByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Enter your business email.")).toBeTruthy();
    expect(screen.getByText("Enter your password.")).toBeTruthy();
    expect(signIn).not.toHaveBeenCalled();
  });

  it("signs in and returns to the page the person came from", async () => {
    signIn.mockResolvedValueOnce(session);
    const router = renderLogin();
    fireEvent.change(await screen.findByLabelText("Business email"), {
      target: { value: " owner@example.test " },
    });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct horse" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/app/users"));
    expect(router.state.location.search).toBe("?tab=1");
    expect(signIn).toHaveBeenCalledWith({ email: "owner@example.test", password: "correct horse" });
  });
});
