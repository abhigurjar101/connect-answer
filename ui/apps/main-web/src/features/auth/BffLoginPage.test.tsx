import { createCookieSessionAdapter, SessionStore } from "@connect/auth-core";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SessionProvider, type Session } from "../../app/session";

const bff = vi.hoisted(() => ({
  startLogin: vi.fn(),
  submitLogin: vi.fn(),
  submitMfa: vi.fn(),
  organization: vi.fn(),
  passkeyOptions: vi.fn(),
  submitPasskey: vi.fn(),
  rewriteApiPath: (path: string) => path,
}));
const device = vi.hoisted(() => ({ getPasskey: vi.fn(), supported: false }));
vi.mock("@connect/auth-core", async (original) => {
  const actual = await original<typeof import("@connect/auth-core")>();
  return { ...actual, getPasskey: device.getPasskey, passkeysSupported: () => device.supported };
});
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
  window.localStorage.clear();
  device.supported = false;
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

async function fillAndSubmit(code = "CA-7KQ2M9XA") {
  bff.organization.mockResolvedValue({ code, name: "Acme DME" });
  fireEvent.change(await screen.findByLabelText("Organization code"), { target: { value: code } });
  fireEvent.change(screen.getByLabelText("Business email"), { target: { value: "a@b.co" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "pw" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("BffLoginPage", () => {
  it("starts the BFF flow with return_to when nobody is signed in", async () => {
    renderAt({ pathname: "/login", state: { from: "/app/users?tab=1" } });
    await waitFor(() => expect(bff.startLogin).toHaveBeenCalledWith("/app/users?tab=1"));
  });

  it("keeps a notice such as a changed password across the trip to Hydra", async () => {
    renderAt({ pathname: "/login", state: { notice: "Your password is changed. Sign in with the new one." } });
    await waitFor(() => expect(bff.startLogin).toHaveBeenCalled());
    cleanup();
    renderAt(`/login${challenge}`);
    expect(await screen.findByText("Your password is changed. Sign in with the new one.")).toBeTruthy();
    expect(window.sessionStorage.getItem("connect.login.notice")).toBeNull();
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
      organization: "CA-7KQ2M9XA",
      email: "a@b.co",
      password: "pw",
    });
    // Remembered on this device for next time (D33).
    expect(window.localStorage.getItem("connect.organization")).toBe("CA-7KQ2M9XA");
  });

  it("asks for a code from the app after the password, then follows redirect_to", async () => {
    bff.submitLogin.mockResolvedValueOnce({ kind: "mfa", ticket: "ticket-1" });
    bff.submitMfa
      .mockResolvedValueOnce({ kind: "error", status: 401, code: "unauthorized", message: "that code is not right" })
      .mockResolvedValueOnce({ kind: "redirect", redirectTo: "http://hydra.test/next" });
    renderAt(`/login${challenge}`);
    await fillAndSubmit();
    const field = await screen.findByLabelText("Code from your app");
    expect(assign).not.toHaveBeenCalled();
    fireEvent.change(field, { target: { value: "000000" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText("That code isn't right. Try the newest code in your app.")).toBeTruthy();
    fireEvent.change(field, { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("http://hydra.test/next"));
    expect(bff.submitMfa).toHaveBeenLastCalledWith({
      loginChallenge: "c".repeat(2000),
      ticket: "ticket-1",
      code: "123456",
    });
  });

  it("takes a recovery code instead, and starts over when the ticket expired", async () => {
    bff.submitLogin.mockResolvedValueOnce({ kind: "mfa", ticket: "ticket-1" });
    bff.submitMfa.mockResolvedValueOnce({
      kind: "error",
      status: 401,
      code: "unauthorized",
      message: "this sign-in has expired. Start again",
    });
    renderAt(`/login${challenge}`);
    await fillAndSubmit();
    fireEvent.click(await screen.findByRole("button", { name: "Use a recovery code instead" }));
    fireEvent.change(screen.getByLabelText("Recovery code"), { target: { value: "abcde-fghjk" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText("That took too long. Sign in again.")).toBeTruthy();
    expect(screen.getByLabelText("Business email")).toBeTruthy();
  });

  it("asks for a code it recognizes before it sends the password", async () => {
    renderAt(`/login${challenge}`);
    bff.organization.mockResolvedValue(null);
    fireEvent.change(await screen.findByLabelText("Organization code"), {
      target: { value: "CA-NOPE0000" },
    });
    fireEvent.change(screen.getByLabelText("Business email"), { target: { value: "a@b.co" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText(/We don't recognize that organization code/)).toBeTruthy();
    expect(bff.submitLogin).not.toHaveBeenCalled();
  });

  it("fills in the organization this device used last", async () => {
    window.localStorage.setItem("connect.organization", "CA-7KQ2M9XA");
    renderAt(`/login${challenge}`);
    const field = (await screen.findByLabelText("Organization code")) as HTMLInputElement;
    expect(field.value).toBe("CA-7KQ2M9XA");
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

  describe("with a passkey", () => {
    async function choosePasskey(code = "CA-NC72969C") {
      device.supported = true;
      bff.organization.mockResolvedValue({ code, name: "Acme DME" });
      renderAt(`/login${challenge}`);
      fireEvent.change(await screen.findByLabelText("Organization code"), { target: { value: code } });
      fireEvent.click(screen.getByRole("button", { name: "Sign in with a passkey" }));
    }

    it("signs in with the organization code and a passkey, no password", async () => {
      bff.passkeyOptions.mockResolvedValue({ options: { challenge: "abc" }, ticket: "t1" });
      device.getPasskey.mockResolvedValue({ id: "cred" });
      bff.submitPasskey.mockResolvedValue({ kind: "redirect", redirectTo: "http://hydra.test/next" });
      await choosePasskey();
      await waitFor(() => expect(assign).toHaveBeenCalledWith("http://hydra.test/next"));
      expect(bff.passkeyOptions).toHaveBeenCalledWith({ loginChallenge: "c".repeat(2000), organization: "CA-NC72969C" });
      expect(device.getPasskey).toHaveBeenCalledWith({ challenge: "abc" });
      expect(bff.submitPasskey).toHaveBeenCalledWith({
        loginChallenge: "c".repeat(2000),
        ticket: "t1",
        credential: { id: "cred" },
      });
      expect(bff.submitLogin).not.toHaveBeenCalled();
      expect(window.localStorage.getItem("connect.organization")).toBe("CA-NC72969C");
    });

    it("explains a passkey this organization doesn't know", async () => {
      bff.passkeyOptions.mockResolvedValue({ options: {}, ticket: "t1" });
      device.getPasskey.mockResolvedValue({ id: "cred" });
      bff.submitPasskey.mockResolvedValue({ kind: "error", status: 401, code: "unauthorized", message: "no" });
      await choosePasskey();
      expect(await screen.findByText(/That passkey isn't set up for this organization/)).toBeTruthy();
      expect(assign).not.toHaveBeenCalled();
    });

    it("says so when the device prompt is cancelled", async () => {
      bff.passkeyOptions.mockResolvedValue({ options: {}, ticket: "t1" });
      device.getPasskey.mockRejectedValue(new DOMException("cancelled", "NotAllowedError"));
      await choosePasskey();
      expect(await screen.findByText(/Passkey sign-in was cancelled/)).toBeTruthy();
      expect(bff.submitPasskey).not.toHaveBeenCalled();
    });

    it("hides the button where the browser can't use passkeys", async () => {
      renderAt(`/login${challenge}`);
      await screen.findByLabelText("Organization code");
      expect(screen.queryByRole("button", { name: "Sign in with a passkey" })).toBeNull();
    });
  });
});